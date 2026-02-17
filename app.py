import streamlit as st
import pandas as pd
import time
import glob
import os
from selenium import webdriver
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from webdriver_manager.chrome import ChromeDriverManager

# --- CONFIGURACIÓN DE LA PÁGINA ---
st.set_page_config(
    page_title="Buscador de Clientes Maps",
    page_icon="🗺️",
    layout="wide"
)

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
                
    return enlaces_vistos, total_archivos

# --- FUNCIÓN 2: EL ROBOT (SCRAPER) ---
def ejecutar_scraper(negocio, lugar, target_results, memoria_existente):
    chrome_options = Options()
    # CONFIGURACIÓN OBLIGATORIA PARA LA NUBE
    chrome_options.add_argument("--headless") 
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--window-size=1920,1080") # Tamaño de pantalla grande para ver todo
    
    # RUTA DEL DRIVER EN LA NUBE
    chrome_options.binary_location = "/usr/bin/chromium"
    
    valid_leads = []
    status_text = st.empty()
    barra_progreso = st.progress(0)
    log_box = st.expander("Ver detalles del proceso (Log)", expanded=True)

    driver = None
    try:
        service = Service("/usr/bin/chromedriver")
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
            st.error("⏳ El panel de resultados tardó mucho en cargar o Google bloqueó la vista.")
            # Intentamos tomar una captura de pantalla oculta para debug si falla
            # driver.save_screenshot("debug_error.png") 
            driver.quit()
            return None

        while len(valid_leads) < target_results:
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
                # Si llevamos muchos intentos sin nuevos, rompemos el ciclo para no quedarnos infinitos
                if len(all_elements) > 100: 
                    break
                continue

            # Procesar candidatos
            main_window = driver.current_window_handle
            
            for candidate in new_candidates:
                if len(valid_leads) >= target_results: break
                
                memoria_existente.add(candidate['link'])
                status_text.info(f"🔎 Analizando: **{candidate['name']}**")

                # Abrir en nueva pestaña
                driver.execute_script("window.open(arguments[0]);", candidate['link'])
                driver.switch_to.window(driver.window_handles[1])
                
                try:
                    # Esperamos a que cargue el botón de teléfono (máx 5 seg por local)
                    wait_local = WebDriverWait(driver, 5)
                    tel_el = wait_local.until(EC.presence_of_element_located((By.XPATH, "//button[starts-with(@data-item-id, 'phone:tel:')]")))
                    phone = tel_el.text
                    
                    # Chequeo de Web
                    try:
                        driver.find_element(By.XPATH, "//a[@data-item-id='authority']")
                        prioridad = "Baja (Tiene Web)"
                        emoji = "🔹"
                    except:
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
                    
                    with log_box:
                        st.text(f"{emoji} {candidate['name']} -> {phone}")

                    progreso = len(valid_leads) / target_results
                    barra_progreso.progress(min(progreso, 1.0))

                except:
                    # Si falla el wait del teléfono, asumimos que no tiene
                    pass

                driver.close()
                driver.switch_to.window(main_window)
        
        driver.quit()
        return pd.DataFrame(valid_leads)

    except Exception as e:
        st.error(f"❌ Ocurrió un error en el proceso: {e}")
        if driver: driver.quit()
        return None

# --- INTERFAZ DE USUARIO (SIDEBAR Y MAIN) ---

st.title("🚀 Extractor de Clientes Google Maps")
st.markdown("""
Esta herramienta busca negocios en Google Maps, extrae sus teléfonos y detecta si tienen página web.
""")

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
    memoria, num_archivos = obtener_memoria_total(archivos_cargados)
    if len(memoria) > 0:
        st.success(f"🧠 Memoria activa: {len(memoria)} locales ya visitados (de {num_archivos} archivos).")
    else:
        st.warning("⚠️ Sin memoria externa. Se buscará desde cero (o solo archivos locales).")

# --- BOTÓN DE ACCIÓN ---
col1, col2 = st.columns([1, 2])
with col1:
    boton_inicio = st.button("🔥 COMENZAR BÚSQUEDA", use_container_width=True, type="primary")

if boton_inicio:
    if not input_negocio or not input_lugar:
        st.error("Por favor ingresa un negocio y un lugar.")
    else:
        st.subheader(f"Buscando {input_cantidad} prospectos nuevos de: {input_negocio}...")
        
        # EJECUCIÓN
        df_resultado = ejecutar_scraper(input_negocio, input_lugar, input_cantidad, memoria)
        
        # RESULTADOS
        if df_resultado is not None and not df_resultado.empty:
            st.success("✅ ¡Búsqueda finalizada con éxito!")
            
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
            st.warning("No se encontraron resultados nuevos o hubo un problema.")
