import streamlit as st
import pandas as pd
import time
import glob
import os
import shutil
import platform
import json
from urllib.parse import quote
import streamlit.components.v1 as components
from datetime import date, timedelta
from selenium import webdriver
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from webdriver_manager.chrome import ChromeDriverManager
from db import (
    init_db,
    start_scrape_run,
    finish_scrape_run,
    get_seen_links_from_db,
    save_leads,
    get_filter_values,
    get_leads,
    get_status_counts,
    update_lead_statuses,
    get_message_templates,
    normalize_phone,
    register_manual_message_action,
    get_manual_message_logs,
    get_lead_ids_with_sent_messages,
)

# --- CONFIGURACIÓN DE LA PÁGINA ---
st.set_page_config(
    page_title="Buscador de Clientes Maps",
    page_icon="🗺️",
    layout="wide"
)

init_db()

# --- FUNCIÓN 1: CEREBRO (MEMORIA) ---
def obtener_memoria_total(archivos_subidos):
    """
    Esta función lee los archivos locales y los que subas a la bandeja
    para crear una lista de links que YA NO debemos visitar.
    """
    enlaces_vistos = set()
    total_archivos = 0

    # 1. Leer archivos que ya existen en la carpeta del proyecto (CSV)
    archivos_locales = glob.glob("*.csv")
    for archivo in archivos_locales:
        try:
            df = pd.read_csv(archivo)
            if 'Link' in df.columns:
                enlaces_vistos.update(df['Link'].dropna().tolist())
                total_archivos += 1
        except: pass

    # 2. Leer archivos subidos por el usuario (Bandeja de Historial)
    if archivos_subidos:
        for archivo in archivos_subidos:
            try:
                # Detectar si es Excel o CSV
                if archivo.name.endswith('.csv'):
                    df = pd.read_csv(archivo)
                elif archivo.name.endswith('.xlsx'):
                    df = pd.read_excel(archivo)
                else:
                    continue
                
                if 'Link' in df.columns:
                    enlaces_vistos.update(df['Link'].dropna().tolist())
                    total_archivos += 1
            except Exception as e:
                st.error(f"Error al leer el archivo {archivo.name}: {e}")
                
    # 3. Leer links guardados de corridas previas en SQLite
    enlaces_db = get_seen_links_from_db()
    enlaces_vistos.update(enlaces_db)

    return enlaces_vistos, total_archivos, len(enlaces_db)

# --- FUNCIÓN 2: EL ROBOT (SCRAPER) ---
def ejecutar_scraper(negocio, lugar, target_results, memoria_existente):
    chrome_options = Options()
    # Configuracion base para ejecucion estable en distintos entornos
    chrome_options.add_argument("--headless") 
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--window-size=1920,1080") # Tamaño de pantalla grande para ver todo

    # En servidores Linux suele existir Chromium en esta ruta fija.
    if platform.system() == "Linux" and os.path.exists("/usr/bin/chromium"):
        chrome_options.binary_location = "/usr/bin/chromium"
    
    valid_leads = []
    status_text = st.empty()
    barra_progreso = st.progress(0)
    log_box = st.expander("Ver detalles del proceso (Log)", expanded=True)
    idle_scrolls = 0
    max_idle_scrolls = 8
    fatal_window_error = None
    batch_size = 8
    max_open_retries = 3

    driver = None
    try:
        # Resolucion multiplataforma del chromedriver:
        # 1) Ruta fija de servidor Linux
        # 2) chromedriver disponible en PATH
        # 3) Descarga automatica con webdriver-manager
        if os.path.exists("/usr/bin/chromedriver"):
            driver_path = "/usr/bin/chromedriver"
        else:
            driver_path = shutil.which("chromedriver")

        if not driver_path:
            driver_path = ChromeDriverManager().install()

        service = Service(driver_path)
        driver = webdriver.Chrome(service=service, options=chrome_options)
        wait = WebDriverWait(driver, 20) # Esperará máximo 20 segundos a que aparezcan las cosas

        with log_box:
            st.write(f"🌐 Navegando a Google Maps buscando: {negocio} en {lugar}...")

        url = f"https://www.google.com/maps/search/{negocio}+en+{lugar}".replace(" ", "+")
        driver.get(url)
        
        # --- 1. INTENTO DE CERRAR COOKIES (Común en servidores) ---
        try:
            # Busca botones que digan "Aceptar todo" o "Reject all" por si acaso
            boton_cookies = wait.until(EC.element_to_be_clickable((By.XPATH, "//button[contains(@aria-label, 'Accept all') or contains(@aria-label, 'Aceptar todo')]")))
            boton_cookies.click()
            st.toast("🍪 Cookies aceptadas automáticamente.")
            time.sleep(2)
        except:
            # Si no hay cookies, seguimos sin problema
            pass

        # --- 2. ESPERAR A QUE CARGUE EL PANEL LATERAL ---
        try:
            # Aquí es donde fallaba antes. Ahora espera hasta 20 seg a que aparezca.
            panel = wait.until(EC.presence_of_element_located((By.XPATH, "//div[@role='feed']")))
        except TimeoutException:
            return {
                "data": None,
                "status": "error",
                "error": "El panel de resultados tardó mucho en cargar o Google bloqueó la vista.",
            }

        while len(valid_leads) < target_results and idle_scrolls < max_idle_scrolls:
            # Scroll usando el panel que ya encontramos
            panel.send_keys(Keys.END)
            time.sleep(3) # Espera breve para que carguen los nuevos items

            all_elements = driver.find_elements(By.CLASS_NAME, "hfpxzc")
            
            new_candidates = []
            for el in all_elements:
                link = el.get_attribute("href")
                nombre = el.get_attribute("aria-label")
                
                if link and link not in memoria_existente and link not in [x['Link'] for x in valid_leads]:
                    new_candidates.append({"link": link, "name": nombre})

            if not new_candidates:
                status_text.warning("🔄 Bajando más para encontrar locales nuevos...")
                idle_scrolls += 1
                continue

            idle_scrolls = 0

            # Procesar candidatos
            main_window = driver.current_window_handle

            for batch_start in range(0, len(new_candidates), batch_size):
                candidate_batch = new_candidates[batch_start: batch_start + batch_size]

                with log_box:
                    st.caption(
                        f"Procesando lote {batch_start // batch_size + 1} "
                        f"({len(candidate_batch)} leads)"
                    )

                for candidate in candidate_batch:
                    if len(valid_leads) >= target_results:
                        break

                    memoria_existente.add(candidate['link'])
                    status_text.info(f"🔎 Analizando: **{candidate['name']}**")

                    attempt = 0
                    processed = False

                    while attempt < max_open_retries and not processed:
                        opened_new_tab = False
                        try:
                            driver.execute_script("window.open(arguments[0]);", candidate['link'])
                            driver.switch_to.window(driver.window_handles[1])
                            opened_new_tab = True

                            # Esperamos a que cargue el botón de teléfono (máx 5 seg por local)
                            wait_local = WebDriverWait(driver, 5)
                            tel_el = wait_local.until(EC.presence_of_element_located((By.XPATH, "//button[starts-with(@data-item-id, 'phone:tel:')]")))
                            phone = tel_el.text

                            # Chequeo de Web
                            try:
                                driver.find_element(By.XPATH, "//a[@data-item-id='authority']")
                                prioridad = "Baja (Tiene Web)"
                                emoji = "🔹"
                            except Exception:
                                prioridad = "ALTA (Huérfano Digital)"
                                emoji = "🚨"

                            nuevo_lead = {
                                "Nombre": candidate['name'],
                                "Telefono": phone,
                                "Prioridad": prioridad,
                                "Link": candidate['link'],
                                "Fecha": time.strftime('%Y-%m-%d')
                            }
                            valid_leads.append(nuevo_lead)
                            processed = True

                            with log_box:
                                st.text(f"{emoji} {candidate['name']} -> {phone}")

                            progreso = len(valid_leads) / target_results
                            barra_progreso.progress(min(progreso, 1.0))

                        except (WebDriverException, TimeoutException) as local_error:
                            attempt += 1
                            if attempt < max_open_retries:
                                backoff = round(1.2 * (2 ** (attempt - 1)), 1)
                                with log_box:
                                    st.caption(
                                        f"Reintento {attempt}/{max_open_retries - 1} para {candidate['name']} "
                                        f"en {backoff}s. Motivo: {local_error}"
                                    )
                                time.sleep(backoff)
                            else:
                                with log_box:
                                    st.caption(f"Se omitió {candidate['name']} tras reintentos.")
                                processed = True
                        except Exception as local_error:
                            with log_box:
                                st.caption(f"Se omitió {candidate['name']} por error local: {local_error}")
                            processed = True
                        finally:
                            if opened_new_tab:
                                try:
                                    driver.close()
                                except WebDriverException:
                                    pass
                                try:
                                    driver.switch_to.window(main_window)
                                except WebDriverException:
                                    fatal_window_error = "Se perdió el control de la ventana principal del navegador."
                                    processed = True

                        if fatal_window_error:
                            break

                    if fatal_window_error:
                        break

                if len(valid_leads) >= target_results: break

                if fatal_window_error:
                    break

                # Pausa corta entre lotes para no saturar Selenium/Google Maps.
                time.sleep(1.2)

            if fatal_window_error:
                break

        if fatal_window_error:
            return {
                "data": pd.DataFrame(valid_leads) if valid_leads else None,
                "status": "error",
                "error": fatal_window_error,
            }

        if len(valid_leads) >= target_results:
            return {
                "data": pd.DataFrame(valid_leads),
                "status": "success",
                "error": None,
            }

        if valid_leads:
            return {
                "data": pd.DataFrame(valid_leads),
                "status": "partial",
                "error": "Se devolvieron resultados parciales por limite de intentos de scroll.",
            }

        return {
            "data": None,
            "status": "no_results",
            "error": "No se detectaron leads nuevos en este intento.",
        }

    except Exception as e:
        return {
            "data": pd.DataFrame(valid_leads) if valid_leads else None,
            "status": "error",
            "error": str(e),
        }
    finally:
        if driver:
            try:
                driver.quit()
            except WebDriverException:
                pass


def renderizar_mensaje(template_text, lead_row):
    nombre = str(lead_row.get("nombre") or "tu negocio")
    ciudad = str(lead_row.get("lugar_busqueda") or "tu ciudad")
    tipo_negocio = str(lead_row.get("negocio_busqueda") or "tu giro")

    rendered = template_text
    rendered = rendered.replace("{{nombre_negocio}}", nombre)
    rendered = rendered.replace("{{ciudad}}", ciudad)
    rendered = rendered.replace("{{tipo_negocio}}", tipo_negocio)
    rendered = rendered.replace("{{problema_detectado}}", "no cuentan con pagina web")
    return rendered


def construir_link_whatsapp(phone_value, message_text):
    phone_normalized = normalize_phone(phone_value)
    if not phone_normalized:
        return None
    return f"https://wa.me/{phone_normalized}?text={quote(message_text)}"


def render_copy_button(button_label, text_to_copy, key):
    safe_text = json.dumps(text_to_copy)
    safe_label = json.dumps(button_label)
    html = f"""
    <button id=\"btn_{key}\" style=\"padding:0.35rem 0.7rem;border-radius:8px;border:1px solid #999;background:#111;color:#fff;cursor:pointer;\"></button>
    <span id=\"status_{key}\" style=\"margin-left:8px;font-size:12px;color:#2e8b57;\"></span>
    <script>
    const btn = document.getElementById('btn_{key}');
    btn.textContent = {safe_label};
    btn.onclick = async () => {{
        try {{
            await navigator.clipboard.writeText({safe_text});
            document.getElementById('status_{key}').textContent = 'copiado';
        }} catch (e) {{
            document.getElementById('status_{key}').textContent = 'no permitido por navegador';
        }}
    }};
    </script>
    """
    components.html(html, height=42)

# --- INTERFAZ DE USUARIO (SIDEBAR Y MAIN) ---

st.title("🚀 Extractor de Clientes Google Maps")
st.markdown("""
Esta herramienta busca negocios en Google Maps, extrae sus teléfonos y detecta si tienen página web.
""")

tab_scraping, tab_leads = st.tabs(["Scraping", "Base de Leads"])

# --- BARRA LATERAL ---
with st.sidebar:
    st.header("1. Configuración de Búsqueda")
    input_negocio = st.text_input("Tipo de Negocio", "Cafeterías")
    input_lugar = st.text_input("Ciudad / Zona", "Xalapa")
    input_cantidad = st.number_input("Cantidad de resultados nuevos", min_value=1, max_value=50, value=5)
    
    st.divider()
    
    st.header("2. Memoria (Historial)")
    st.info("Sube aquí tus archivos Excel o CSV anteriores. El programa leerá la columna 'Link' y NO volverá a buscar esos negocios.")
    
    archivos_cargados = st.file_uploader(
        "Arrastra archivos aquí (.csv o .xlsx)", 
        type=["csv", "xlsx"], 
        accept_multiple_files=True
    )
    
    # Cargar memoria al instante para mostrar estadísticas
    memoria, num_archivos, total_db = obtener_memoria_total(archivos_cargados)
    if len(memoria) > 0:
        st.success(
            f"🧠 Memoria activa: {len(memoria)} locales ya visitados "
            f"({total_db} en base de datos, {num_archivos} archivos cargados)."
        )
    else:
        st.warning("⚠️ Sin memoria externa. Se buscará desde cero (o solo archivos locales).")

with tab_scraping:
    # --- BOTÓN DE ACCIÓN ---
    col1, col2 = st.columns([1, 2])
    with col1:
        boton_inicio = st.button("🔥 COMENZAR BÚSQUEDA", use_container_width=True, type="primary")

    if boton_inicio:
        if not input_negocio or not input_lugar:
            st.error("Por favor ingresa un negocio y un lugar.")
        else:
            run_id = start_scrape_run(input_negocio, input_lugar, int(input_cantidad))
            st.subheader(f"Buscando {input_cantidad} prospectos nuevos de: {input_negocio}...")

            # EJECUCIÓN
            resultado = ejecutar_scraper(input_negocio, input_lugar, input_cantidad, memoria)
            df_resultado = resultado.get("data")
            status_scrape = resultado.get("status")
            error_scrape = resultado.get("error")
            
            # RESULTADOS
            if df_resultado is not None and not df_resultado.empty:
                guardados, omitidos = save_leads(
                    df_resultado.to_dict("records"),
                    negocio=input_negocio,
                    lugar=input_lugar,
                    run_id=run_id,
                )
                run_status = "success" if status_scrape in {"success", "partial"} else "no_results"
                finish_scrape_run(run_id, run_status, error_scrape)

                if status_scrape == "partial":
                    st.warning("⚠️ Búsqueda finalizada con resultados parciales.")
                    if error_scrape:
                        st.caption(error_scrape)
                else:
                    st.success("✅ ¡Búsqueda finalizada con éxito!")

                st.info(f"💾 Base de datos actualizada: {guardados} registros procesados, {omitidos} omitidos por teléfono duplicado.")
                
                # Mostrar Tabla Interactiva
                st.dataframe(df_resultado, use_container_width=True)
                
                # Preparar Descarga
                nombre_archivo = f"Prospectos_{input_negocio}_{input_lugar}_{time.strftime('%Y%m%d_%H%M')}.csv"
                csv = df_resultado.to_csv(index=False).encode('utf-8-sig')
                
                st.download_button(
                    label="📥 Descargar Resultados (CSV)",
                    data=csv,
                    file_name=nombre_archivo,
                    mime="text/csv",
                    type="primary"
                )
            else:
                if status_scrape == "error":
                    finish_scrape_run(run_id, "error", error_scrape)
                    st.error(f"❌ Error en scraping: {error_scrape}")
                else:
                    finish_scrape_run(run_id, "no_results", error_scrape)
                    st.warning(error_scrape or "No se encontraron resultados nuevos o hubo un problema.")

with tab_leads:
    st.subheader("Base de Leads")

    counts = get_status_counts()
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Total", counts.get("total", 0))
    c2.metric("Nuevos", counts.get("nuevo", 0))
    c3.metric("Contactados", counts.get("contactado", 0))
    c4.metric("Interesados", counts.get("interesado", 0))
    c5.metric("No interesados", counts.get("no_interesado", 0))
    c6.metric("Cerrados", counts.get("cerrado", 0))

    opciones = get_filter_values()
    estados_disponibles = ["nuevo", "contactado", "interesado", "no_interesado", "cerrado"]

    f1, f2, f3, f4 = st.columns([2, 1, 1, 2])
    with f1:
        filtro_busqueda = st.text_input("Buscar por nombre o teléfono", "")
    with f2:
        filtro_web = st.selectbox("Web", ["Todos", "Sin web", "Con web"], index=0)
    with f3:
        filtro_ciudad = st.selectbox("Ciudad", ["Todos"] + opciones["ciudades"], index=0)
    with f4:
        filtro_negocio = st.selectbox("Tipo de negocio", ["Todos"] + opciones["negocios"], index=0)

    filtro_estados = st.multiselect(
        "Estados",
        options=estados_disponibles,
        default=estados_disponibles,
    )

    rows = get_leads(
        nombre_o_telefono=filtro_busqueda,
        ciudad=filtro_ciudad,
        negocio=filtro_negocio,
        filtro_web=filtro_web,
        estados=filtro_estados,
    )

    if rows:
        df_leads = pd.DataFrame([dict(row) for row in rows])
        df_leads["web"] = df_leads["tiene_web"].map({1: "Sí", 0: "No"})
        df_leads = df_leads[
            [
                "id",
                "nombre",
                "telefono_raw",
                "telefono_normalizado",
                "web",
                "estado_lead",
                "prioridad",
                "lugar_busqueda",
                "negocio_busqueda",
                "fecha",
                "maps_link",
            ]
        ]

        edited_df = st.data_editor(
            df_leads,
            use_container_width=True,
            hide_index=True,
            column_config={
                "estado_lead": st.column_config.SelectboxColumn(
                    "estado_lead",
                    options=estados_disponibles,
                    required=True,
                ),
                "maps_link": st.column_config.LinkColumn("maps_link"),
            },
            disabled=[
                "id",
                "nombre",
                "telefono_raw",
                "telefono_normalizado",
                "web",
                "prioridad",
                "lugar_busqueda",
                "negocio_busqueda",
                "fecha",
                "maps_link",
            ],
        )

        if st.button("Guardar cambios de estado", type="primary"):
            cambios = []
            for _, row in edited_df.iterrows():
                original = df_leads.loc[df_leads["id"] == row["id"], "estado_lead"].iloc[0]
                if row["estado_lead"] != original:
                    cambios.append((int(row["id"]), str(row["estado_lead"])))

            if cambios:
                total = update_lead_statuses(cambios)
                st.success(f"Estados actualizados: {total}")
                st.rerun()
            else:
                st.info("No hay cambios por guardar.")

        csv_leads = edited_df.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="📥 Descargar Leads Filtrados (CSV)",
            data=csv_leads,
            file_name=f"leads_filtrados_{time.strftime('%Y%m%d_%H%M')}.csv",
            mime="text/csv",
        )

        st.divider()
        st.subheader("Mensajeria Manual Asistida")
        st.caption("Visualiza todas las plantillas por lead, copia la mejor y envia por WhatsApp Web.")

        templates = get_message_templates()
        if not templates:
            st.warning("No hay plantillas disponibles.")
        else:
            st.markdown("### Biblioteca de plantillas")
            for t in templates:
                with st.expander(f"{t['name']} ({t['offer_plan']})", expanded=False):
                    st.text_area(
                        "Contenido base",
                        value=t["content"],
                        height=120,
                        key=f"template_lib_{t['id']}",
                    )

            sent_ids = get_lead_ids_with_sent_messages()
            solo_sin_web = st.checkbox("Solo leads sin web", value=True)
            ocultar_ya_enviados = st.checkbox(
                "Ocultar leads ya enviados (sent_manual)",
                value=True,
            )
            limite = st.slider("Cantidad maxima de leads en acciones", min_value=1, max_value=80, value=12)

            image_files = st.file_uploader(
                "Imagenes para adjuntar manualmente (opcional)",
                type=["png", "jpg", "jpeg", "webp"],
                accept_multiple_files=True,
                key="message_image_assets",
            )
            image_names = [img.name for img in image_files] if image_files else []

            lead_records = [dict(r) for r in rows]
            if solo_sin_web:
                lead_records = [r for r in lead_records if int(r.get("tiene_web", 0)) == 0]
            if ocultar_ya_enviados:
                lead_records = [r for r in lead_records if int(r.get("id")) not in sent_ids]

            lead_records = lead_records[:limite]

            if not lead_records:
                st.info("No hay leads disponibles para mensajeria con los filtros actuales.")
            else:
                st.write(f"Leads listos para accion: {len(lead_records)}")
                st.markdown("### Acciones por lead")
                total_links_generados = 0

                for idx, lead in enumerate(lead_records[:20]):
                    lead_id = int(lead["id"])
                    lead_name = lead.get("nombre") or "Sin nombre"
                    lead_phone = lead.get("telefono_raw") or "Sin telefono"

                    with st.expander(f"{lead_name} | {lead_phone}", expanded=False):
                        nota = st.text_input(
                            "Nota",
                            value="",
                            key=f"note_{lead_id}_{idx}",
                            placeholder="Ej: pidió cotización, no respondió, etc.",
                        )

                        selected_image_name = ""
                        if image_names:
                            selected_image_name = st.selectbox(
                                "Imagen de apoyo (manual)",
                                options=["(sin imagen)"] + image_names,
                                index=0,
                                key=f"img_sel_{lead_id}_{idx}",
                            )
                            if selected_image_name == "(sin imagen)":
                                selected_image_name = ""

                        st.caption(
                            "Nota: WhatsApp Web no permite precargar imagen por URL en este flujo; "
                            "usa esta seleccion como referencia para adjuntarla manualmente."
                        )

                        for t in templates:
                            template_name = t["name"]
                            rendered = renderizar_mensaje(t["content"], lead)
                            wa_link = construir_link_whatsapp(lead.get("telefono_raw"), rendered)
                            if not wa_link:
                                continue
                            total_links_generados += 1

                            st.markdown(f"**Plantilla:** {template_name}")
                            st.text_area(
                                "Mensaje",
                                value=rendered,
                                height=120,
                                key=f"msg_{lead_id}_{t['id']}_{idx}",
                            )

                            cta1, cta2, cta3, cta4 = st.columns([1, 1, 1, 1])
                            with cta1:
                                render_copy_button(
                                    "Copiar",
                                    rendered,
                                    key=f"copy_{lead_id}_{t['id']}_{idx}",
                                )
                            with cta2:
                                st.link_button("Abrir WhatsApp", wa_link, use_container_width=True)
                            with cta3:
                                if st.button("Marcar enviado", key=f"sent_{lead_id}_{t['id']}_{idx}"):
                                    register_manual_message_action(
                                        lead_id=lead_id,
                                        template_name=template_name,
                                        rendered_message=rendered,
                                        whatsapp_link=wa_link,
                                        action="sent_manual",
                                        note=nota,
                                        image_name=selected_image_name,
                                    )
                                    st.success("Enviado registrado y lead movido a contactado")
                                    st.rerun()
                            with cta4:
                                if st.button("No enviado", key=f"nosent_{lead_id}_{t['id']}_{idx}"):
                                    register_manual_message_action(
                                        lead_id=lead_id,
                                        template_name=template_name,
                                        rendered_message=rendered,
                                        whatsapp_link=wa_link,
                                        action="not_sent",
                                        note=nota,
                                        image_name=selected_image_name,
                                    )
                                    st.warning("Registro guardado como no enviado")
                                    st.rerun()

                            st.divider()

                if total_links_generados == 0:
                    st.warning("No se pudieron generar links de WhatsApp por formato de telefono.")

                st.markdown("### Historial reciente de mensajes manuales")
                h1, h2, h3 = st.columns(3)
                with h1:
                    action_filter = st.selectbox(
                        "Accion",
                        options=["Todos", "sent_manual", "not_sent"],
                        index=0,
                    )
                with h2:
                    date_from = st.date_input("Desde", value=date.today() - timedelta(days=30))
                with h3:
                    date_to = st.date_input("Hasta", value=date.today())

                logs = get_manual_message_logs(
                    action=action_filter,
                    date_from=str(date_from),
                    date_to=str(date_to),
                    limit=100,
                )
                if logs:
                    logs_df = pd.DataFrame([dict(r) for r in logs])
                    st.dataframe(
                        logs_df[
                            [
                                "created_at",
                                "lead_id",
                                "lead_nombre",
                                "telefono",
                                "template_name",
                                "action",
                                "note",
                                "image_name",
                            ]
                        ],
                        use_container_width=True,
                        hide_index=True,
                    )
                else:
                    st.info("Sin historial de envios manuales aun.")
    else:
        st.info("No hay leads con los filtros actuales.")
