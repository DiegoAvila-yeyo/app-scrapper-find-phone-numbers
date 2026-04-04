# Extractor de Clientes Google Maps

Aplicacion en Streamlit para:
- Buscar negocios en Google Maps.
- Extraer telefonos y clasificar si tienen web o no.
- Guardar historico de leads en SQLite.
- Gestionar estados comerciales del lead.
- Generar mensajes personalizados por plantilla y abrir WhatsApp Web (modo manual asistido).
- Registrar historial de envios manuales (enviado/no enviado, nota, imagen de apoyo).

## Requisitos

- Python 3.10+
- Google Chrome o Chromium instalado
- Internet estable

## Instalacion

1. Clona el repositorio:

```bash
git clone https://github.com/DiegoAvila-yeyo/app-scrapper-find-phone-numbers.git
cd app-scrapper-find-phone-numbers
```

2. Crea y activa un entorno virtual:

macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Windows (PowerShell):

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
```

3. Instala dependencias:

```bash
pip install -r requirements.txt
```

## Ejecutar en local

Desde la carpeta del proyecto:

```bash
python -m streamlit run app.py --server.port 8501
```

Abrir en navegador:
- http://localhost:8501

## Flujo de uso

1. Configura Tipo de negocio, Ciudad/Zona y cantidad de resultados.
2. (Opcional) Sube archivos CSV/XLSX para memoria historica.
3. Pulsa COMENZAR BUSQUEDA.
4. Revisa resultados y exporta CSV si lo necesitas.
5. Ve a Base de Leads para:
   - Filtrar por ciudad, web, estado, nombre o telefono.
   - Actualizar estado del lead (nuevo/contactado/interesado/no_interesado/cerrado).
6. En Mensajeria Manual Asistida:
   - Revisa todas las plantillas por lead.
   - Copia el mensaje que prefieras.
   - Abre WhatsApp Web con texto precargado.
   - Marca enviado/no enviado con nota.
   - Consulta historial filtrable por accion y fechas.

## Estructura principal

- `app.py`: interfaz Streamlit y flujo de scraping/CRM/mensajeria.
- `db.py`: capa SQLite (leads, corridas, plantillas, historial manual).
- `requirements.txt`: dependencias Python.

## Notas importantes

- La base de datos local se crea en `data/leads.db`.
- `data/` y caches locales no se versionan (ver `.gitignore`).
- El envio de WhatsApp es manual asistido (sin API): se abre `wa.me` y el envio final lo hace el usuario.
- Si un lead se marca como enviado manual, su estado se actualiza automaticamente a `contactado`.

## Troubleshooting rapido

- Error: `File does not exist: app.py`
  - Ejecuta el comando desde la carpeta del repo.

- Error de webdriver/chrome
  - Verifica que Chrome/Chromium este instalado.
  - Reinicia la app y vuelve a intentar.

- Puerto ocupado
  - Cambia puerto, por ejemplo:

```bash
python -m streamlit run app.py --server.port 8510
```

## Contribucion interna

Antes de subir cambios:

```bash
python -m py_compile app.py db.py
git status
```

Commit y push:

```bash
git add .
git commit -m "feat: descripcion del cambio"
git push origin main
```
