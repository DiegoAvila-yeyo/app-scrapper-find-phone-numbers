import os
import sqlite3
import time
from typing import Dict, Iterable, List, Optional, Set, Tuple


def _db_path() -> str:
    base_dir = os.path.dirname(os.path.abspath(__file__))
    data_dir = os.path.join(base_dir, "data")
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "leads.db")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS scrape_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                negocio TEXT NOT NULL,
                lugar TEXT NOT NULL,
                target_results INTEGER NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                status TEXT NOT NULL,
                error_message TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER,
                nombre TEXT,
                telefono_raw TEXT,
                telefono_normalizado TEXT,
                prioridad TEXT,
                tiene_web INTEGER NOT NULL DEFAULT 0,
                estado_lead TEXT NOT NULL DEFAULT 'nuevo',
                maps_link TEXT NOT NULL,
                fecha TEXT,
                negocio_busqueda TEXT,
                lugar_busqueda TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT,
                UNIQUE(maps_link),
                FOREIGN KEY(run_id) REFERENCES scrape_runs(id)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_leads_phone
            ON leads(telefono_normalizado)
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS message_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                offer_plan TEXT,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS message_drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id INTEGER NOT NULL,
                template_name TEXT NOT NULL,
                rendered_message TEXT NOT NULL,
                whatsapp_link TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(lead_id) REFERENCES leads(id)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS manual_message_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id INTEGER NOT NULL,
                template_name TEXT NOT NULL,
                rendered_message TEXT NOT NULL,
                whatsapp_link TEXT NOT NULL,
                action TEXT NOT NULL,
                note TEXT,
                image_name TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(lead_id) REFERENCES leads(id)
            )
            """
        )

        # Migracion ligera para bases creadas antes de Fase 2.
        existing_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(leads)").fetchall()
        }
        if "estado_lead" not in existing_columns:
            conn.execute(
                "ALTER TABLE leads ADD COLUMN estado_lead TEXT NOT NULL DEFAULT 'nuevo'"
            )

        manual_log_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(manual_message_logs)").fetchall()
        }
        if "image_name" not in manual_log_columns:
            conn.execute("ALTER TABLE manual_message_logs ADD COLUMN image_name TEXT")

        _seed_default_templates(conn)


def _seed_default_templates(conn: sqlite3.Connection) -> None:
    created_at = time.strftime("%Y-%m-%d %H:%M:%S")
    templates = [
        (
            "Prospeccion BASIC",
            "BASIC",
            "Hola {{nombre_negocio}}, vi su presencia en Google Maps en {{ciudad}} y notamos que actualmente {{problema_detectado}}. En Lavil desarrollamos Landing Page profesional desde $3,000 MXN + mantenimiento de $500 MXN/mes para ayudarte a captar mas clientes. Si quieres, te comparto propuesta express para {{tipo_negocio}}.",
        ),
        (
            "Prospeccion ESTANDAR",
            "ESTANDAR",
            "Hola {{nombre_negocio}}, revisando su negocio en {{ciudad}} vimos oportunidad para digitalizar su presencia. En Lavil tenemos plan de crecimiento (5 paginas) desde $4,000 MXN + mantenimiento de $500 MXN/mes, ideal para mostrar servicios, mapa y contacto por WhatsApp. Te mando demo y tiempos?",
        ),
        (
            "Prospeccion PRO E-commerce",
            "PRO",
            "Hola {{nombre_negocio}}, detectamos que {{problema_detectado}} y puede haber ventas que hoy se estan perdiendo. En Lavil implementamos e-commerce integral desde $5,000 MXN + mantenimiento de $500 MXN/mes, con catalogo, carrito y pagos en linea. Te interesa una propuesta a medida para {{ciudad}}?",
        ),
        (
            "Upsell AUTO-REPLY",
            "AUTO-REPLY",
            "Hola {{nombre_negocio}}, ademas de la web podemos automatizar WhatsApp y Messenger para responder prospectos al instante. Nuestro plan AUTO-REPLY inicia en $2,500 MXN + mantenimiento de $500 MXN/mes y evita perder clientes por respuesta tardia. Te muestro como quedaria para {{tipo_negocio}}?",
        ),
        (
            "Upsell SMART SCHEDULER",
            "SMART SCHEDULER",
            "Hola {{nombre_negocio}}, tambien podemos automatizar tu agenda: reservas, recordatorios y reagendado en WhatsApp sin intervencion manual. SMART SCHEDULER inicia en $3,500 MXN + $500 MXN/mes. Te explico como aplicarlo a {{tipo_negocio}} en {{ciudad}}?",
        ),
        (
            "Upsell AI AGENT PRO",
            "AI AGENT PRO",
            "Hola {{nombre_negocio}}, si quieres escalar atencion y ventas, en Lavil armamos un agente IA entrenado con info de tu negocio (Web + WhatsApp + Facebook). AI AGENT PRO desde $5,500 MXN + $500 MXN/mes (consumo IA aparte). Te paso un ejemplo real para {{tipo_negocio}}?",
        ),
    ]

    for name, offer_plan, content in templates:
        conn.execute(
            """
            INSERT OR IGNORE INTO message_templates (name, offer_plan, content, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (name, offer_plan, content, created_at),
        )


def start_scrape_run(negocio: str, lugar: str, target_results: int) -> int:
    started_at = time.strftime("%Y-%m-%d %H:%M:%S")
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO scrape_runs (negocio, lugar, target_results, started_at, status)
            VALUES (?, ?, ?, ?, ?)
            """,
            (negocio, lugar, int(target_results), started_at, "running"),
        )
        return int(cursor.lastrowid)


def finish_scrape_run(run_id: int, status: str, error_message: Optional[str] = None) -> None:
    finished_at = time.strftime("%Y-%m-%d %H:%M:%S")
    with _connect() as conn:
        conn.execute(
            """
            UPDATE scrape_runs
            SET finished_at = ?, status = ?, error_message = ?
            WHERE id = ?
            """,
            (finished_at, status, error_message, int(run_id)),
        )


def normalize_phone(phone: Optional[str]) -> Optional[str]:
    if not phone:
        return None

    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    if len(digits) < 10:
        return None

    # Estandariza a MX por defecto: +52 + 10 digitos locales.
    local_10 = digits[-10:]
    return f"52{local_10}"


def get_seen_links_from_db() -> Set[str]:
    with _connect() as conn:
        rows = conn.execute("SELECT maps_link FROM leads WHERE maps_link IS NOT NULL").fetchall()
    return {row["maps_link"] for row in rows if row["maps_link"]}


def get_phone_duplicates_in_db(phone_normalized: Optional[str]) -> bool:
    if not phone_normalized:
        return False
    with _connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM leads WHERE telefono_normalizado = ? LIMIT 1",
            (phone_normalized,),
        ).fetchone()
    return bool(row)


def save_leads(
    rows: Iterable[Dict],
    negocio: str,
    lugar: str,
    run_id: Optional[int] = None,
) -> Tuple[int, int]:
    inserted_or_updated = 0
    skipped_phone_duplicates = 0

    created_at = time.strftime("%Y-%m-%d %H:%M:%S")
    updated_at = created_at

    with _connect() as conn:
        for row in rows:
            maps_link = row.get("Link")
            if not maps_link:
                continue

            telefono_raw = row.get("Telefono")
            telefono_normalizado = normalize_phone(telefono_raw)
            prioridad = row.get("Prioridad")
            tiene_web = 1 if "Tiene Web" in str(prioridad) else 0

            # Dedupe por telefono: si ya existe en otro registro, se omite.
            if telefono_normalizado:
                existing_by_phone = conn.execute(
                    """
                    SELECT id, maps_link
                    FROM leads
                    WHERE telefono_normalizado = ?
                    LIMIT 1
                    """,
                    (telefono_normalizado,),
                ).fetchone()
                if existing_by_phone and existing_by_phone["maps_link"] != maps_link:
                    skipped_phone_duplicates += 1
                    continue

            conn.execute(
                """
                INSERT INTO leads (
                    run_id, nombre, telefono_raw, telefono_normalizado, prioridad,
                    tiene_web, estado_lead, maps_link, fecha, negocio_busqueda, lugar_busqueda,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(maps_link) DO UPDATE SET
                    run_id = excluded.run_id,
                    nombre = excluded.nombre,
                    telefono_raw = excluded.telefono_raw,
                    telefono_normalizado = excluded.telefono_normalizado,
                    prioridad = excluded.prioridad,
                    tiene_web = excluded.tiene_web,
                    estado_lead = leads.estado_lead,
                    fecha = excluded.fecha,
                    negocio_busqueda = excluded.negocio_busqueda,
                    lugar_busqueda = excluded.lugar_busqueda,
                    updated_at = excluded.updated_at
                """,
                (
                    run_id,
                    row.get("Nombre"),
                    telefono_raw,
                    telefono_normalizado,
                    prioridad,
                    tiene_web,
                    "nuevo",
                    maps_link,
                    row.get("Fecha"),
                    negocio,
                    lugar,
                    created_at,
                    updated_at,
                ),
            )
            inserted_or_updated += 1

    return inserted_or_updated, skipped_phone_duplicates


def get_filter_values() -> Dict[str, List[str]]:
    with _connect() as conn:
        ciudades = [
            row["lugar_busqueda"]
            for row in conn.execute(
                """
                SELECT DISTINCT lugar_busqueda
                FROM leads
                WHERE lugar_busqueda IS NOT NULL AND TRIM(lugar_busqueda) <> ''
                ORDER BY lugar_busqueda
                """
            ).fetchall()
        ]
        negocios = [
            row["negocio_busqueda"]
            for row in conn.execute(
                """
                SELECT DISTINCT negocio_busqueda
                FROM leads
                WHERE negocio_busqueda IS NOT NULL AND TRIM(negocio_busqueda) <> ''
                ORDER BY negocio_busqueda
                """
            ).fetchall()
        ]
    return {"ciudades": ciudades, "negocios": negocios}


def get_leads(
    nombre_o_telefono: str = "",
    ciudad: str = "Todos",
    negocio: str = "Todos",
    filtro_web: str = "Todos",
    estados: Optional[List[str]] = None,
) -> List[sqlite3.Row]:
    query = """
        SELECT
            id,
            nombre,
            telefono_raw,
            telefono_normalizado,
            prioridad,
            tiene_web,
            estado_lead,
            maps_link,
            fecha,
            negocio_busqueda,
            lugar_busqueda,
            created_at,
            updated_at
        FROM leads
        WHERE 1=1
    """
    params: List = []

    if nombre_o_telefono.strip():
        query += " AND (LOWER(COALESCE(nombre, '')) LIKE ? OR COALESCE(telefono_raw, '') LIKE ?)"
        like = f"%{nombre_o_telefono.strip().lower()}%"
        params.extend([like, f"%{nombre_o_telefono.strip()}%"])

    if ciudad != "Todos":
        query += " AND lugar_busqueda = ?"
        params.append(ciudad)

    if negocio != "Todos":
        query += " AND negocio_busqueda = ?"
        params.append(negocio)

    if filtro_web == "Con web":
        query += " AND tiene_web = 1"
    elif filtro_web == "Sin web":
        query += " AND tiene_web = 0"

    if estados:
        placeholders = ",".join("?" for _ in estados)
        query += f" AND estado_lead IN ({placeholders})"
        params.extend(estados)

    query += " ORDER BY datetime(COALESCE(updated_at, created_at)) DESC"

    with _connect() as conn:
        return conn.execute(query, params).fetchall()


def get_status_counts() -> Dict[str, int]:
    base_counts = {
        "nuevo": 0,
        "contactado": 0,
        "interesado": 0,
        "no_interesado": 0,
        "cerrado": 0,
    }
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT estado_lead, COUNT(*) AS total
            FROM leads
            GROUP BY estado_lead
            """
        ).fetchall()

    for row in rows:
        key = row["estado_lead"]
        if key in base_counts:
            base_counts[key] = int(row["total"])

    base_counts["total"] = sum(base_counts.values())
    return base_counts


def update_lead_statuses(changes: Iterable[Tuple[int, str]]) -> int:
    applied = 0
    updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
    with _connect() as conn:
        for lead_id, status in changes:
            conn.execute(
                """
                UPDATE leads
                SET estado_lead = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, updated_at, int(lead_id)),
            )
            applied += 1
    return applied


def get_message_templates() -> List[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute(
            """
            SELECT id, name, offer_plan, content
            FROM message_templates
            ORDER BY name ASC
            """
        ).fetchall()


def save_message_drafts(rows: Iterable[Tuple[int, str, str, str]]) -> int:
    created_at = time.strftime("%Y-%m-%d %H:%M:%S")
    total = 0
    with _connect() as conn:
        for lead_id, template_name, rendered_message, whatsapp_link in rows:
            conn.execute(
                """
                INSERT INTO message_drafts (
                    lead_id,
                    template_name,
                    rendered_message,
                    whatsapp_link,
                    created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    int(lead_id),
                    template_name,
                    rendered_message,
                    whatsapp_link,
                    created_at,
                ),
            )
            total += 1
    return total


def log_manual_message_event(
    lead_id: int,
    template_name: str,
    rendered_message: str,
    whatsapp_link: str,
    action: str,
    note: str = "",
    image_name: str = "",
) -> None:
    allowed_actions = {"sent_manual", "not_sent"}
    if action not in allowed_actions:
        raise ValueError(f"Accion no permitida: {action}")

    created_at = time.strftime("%Y-%m-%d %H:%M:%S")
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO manual_message_logs (
                lead_id,
                template_name,
                rendered_message,
                whatsapp_link,
                action,
                note,
                image_name,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(lead_id),
                template_name,
                rendered_message,
                whatsapp_link,
                action,
                note,
                image_name,
                created_at,
            ),
        )


def register_manual_message_action(
    lead_id: int,
    template_name: str,
    rendered_message: str,
    whatsapp_link: str,
    action: str,
    note: str = "",
    image_name: str = "",
) -> None:
    """
    Registra la accion manual y sincroniza estado del lead en una sola transaccion.
    - sent_manual -> contactado
    - not_sent -> mantiene estado actual
    """
    allowed_actions = {"sent_manual", "not_sent"}
    if action not in allowed_actions:
        raise ValueError(f"Accion no permitida: {action}")

    created_at = time.strftime("%Y-%m-%d %H:%M:%S")
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO manual_message_logs (
                lead_id,
                template_name,
                rendered_message,
                whatsapp_link,
                action,
                note,
                image_name,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(lead_id),
                template_name,
                rendered_message,
                whatsapp_link,
                action,
                note,
                image_name,
                created_at,
            ),
        )

        if action == "sent_manual":
            conn.execute(
                """
                UPDATE leads
                SET estado_lead = 'contactado',
                    updated_at = ?
                WHERE id = ?
                """,
                (created_at, int(lead_id)),
            )


def get_recent_manual_message_logs(limit: int = 50) -> List[sqlite3.Row]:
    return get_manual_message_logs(limit=limit)


def get_manual_message_logs(
    action: str = "Todos",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    limit: int = 100,
) -> List[sqlite3.Row]:
    query = """
        SELECT
            m.id,
            m.lead_id,
            l.nombre AS lead_nombre,
            l.telefono_raw AS telefono,
            m.template_name,
            m.action,
            m.note,
            m.image_name,
            m.created_at
        FROM manual_message_logs m
        LEFT JOIN leads l ON l.id = m.lead_id
        WHERE 1=1
    """
    params: List = []

    if action != "Todos":
        query += " AND m.action = ?"
        params.append(action)

    if date_from:
        query += " AND date(m.created_at) >= date(?)"
        params.append(date_from)

    if date_to:
        query += " AND date(m.created_at) <= date(?)"
        params.append(date_to)

    query += " ORDER BY datetime(m.created_at) DESC, m.id DESC LIMIT ?"
    params.append(int(limit))

    with _connect() as conn:
        return conn.execute(query, params).fetchall()


def get_lead_ids_with_sent_messages() -> Set[int]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT lead_id
            FROM manual_message_logs
            WHERE action = 'sent_manual'
            """
        ).fetchall()
    return {int(row["lead_id"]) for row in rows}
