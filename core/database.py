from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


# ---------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "mast_siril.db"

DATABASE_VERSION = 5
PRODUCT_CACHE_TTL_DAYS = 30


# ---------------------------------------------------------------------
# Connexion
# ---------------------------------------------------------------------

def get_connection() -> sqlite3.Connection:
    """
    Ouvre une connexion à la base SQLite.
    La base et son dossier sont créés automatiquement si nécessaire.
    """

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        DB_PATH,
        timeout=30,
    )

    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA busy_timeout = 30000")

    return connection


@contextmanager
def database_connection() -> Iterator[sqlite3.Connection]:
    """
    Fournit une connexion avec validation automatique de la transaction.
    En cas d'erreur, les modifications sont annulées.
    """

    connection = get_connection()

    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


# ---------------------------------------------------------------------
# Initialisation et versionnement
# ---------------------------------------------------------------------

def init_database() -> None:
    """
    Initialise la base et crée les tables nécessaires.
    Peut être appelée à chaque démarrage de l'application.
    """

    with database_connection() as connection:

        connection.executescript("""
            CREATE TABLE IF NOT EXISTS searches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target TEXT NOT NULL,
                canonical_target TEXT,
                ra REAL,
                dec REAL,
                radius REAL NOT NULL,
                mission TEXT NOT NULL,
                search_date TEXT NOT NULL,
                last_checked TEXT
            );

            CREATE TABLE IF NOT EXISTS observations (
                obsid TEXT PRIMARY KEY,
                obs_collection TEXT,
                instrument_name TEXT,
                filters TEXT,
                target_name TEXT,
                s_ra REAL,
                s_dec REAL,
                t_min REAL,
                t_max REAL,
                calib_level INTEGER,
                dataproduct_type TEXT,
                metadata_json TEXT NOT NULL,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS search_observations (
                search_id INTEGER NOT NULL,
                obsid TEXT NOT NULL,

                PRIMARY KEY (search_id, obsid),

                FOREIGN KEY (search_id)
                    REFERENCES searches(id)
                    ON DELETE CASCADE,

                FOREIGN KEY (obsid)
                    REFERENCES observations(obsid)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS products (
                product_id TEXT NOT NULL,
                obsid TEXT NOT NULL,
                product_filename TEXT,
                product_type TEXT,
                data_uri TEXT,
                size_bytes INTEGER,
                metadata_json TEXT NOT NULL,
                first_seen TEXT NOT NULL,
                last_checked TEXT NOT NULL,

                PRIMARY KEY (obsid, product_id),

                FOREIGN KEY (obsid)
                    REFERENCES observations(obsid)
                    ON DELETE CASCADE
            );
            
            CREATE TABLE IF NOT EXISTS product_queries (
                obsid TEXT PRIMARY KEY,
                checked_at TEXT,
                last_attempt_at TEXT,
                last_error TEXT,
                observation_metadata_json TEXT,
                FOREIGN KEY (obsid) REFERENCES observations(obsid)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS observation_file_types (
                obsid TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                checked_at TEXT NOT NULL,
                observation_metadata_json TEXT NOT NULL,
                FOREIGN KEY (obsid) REFERENCES observations(obsid)
                    ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_observations_collection
                ON observations(obs_collection);

            CREATE INDEX IF NOT EXISTS idx_observations_instrument
                ON observations(instrument_name);

            CREATE INDEX IF NOT EXISTS idx_products_obsid
                ON products(obsid);

            CREATE INDEX IF NOT EXISTS idx_searches_target
                ON searches(target);
        """)

        connection.execute("BEGIN IMMEDIATE")
        query_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(product_queries)")
        }
        if "observation_metadata_json" not in query_columns:
            connection.execute(
                "ALTER TABLE product_queries ADD COLUMN observation_metadata_json TEXT"
            )
        product_columns = connection.execute("PRAGMA table_info(products)").fetchall()
        primary_key = [
            row["name"] for row in sorted(product_columns, key=lambda row: row["pk"])
            if row["pk"]
        ]
        if primary_key == ["product_id"]:
            connection.execute("""
                CREATE TABLE products_by_observation (
                    product_id TEXT NOT NULL,
                    obsid TEXT NOT NULL,
                    product_filename TEXT,
                    product_type TEXT,
                    data_uri TEXT,
                    size_bytes INTEGER,
                    metadata_json TEXT NOT NULL,
                    first_seen TEXT NOT NULL,
                    last_checked TEXT NOT NULL,
                    PRIMARY KEY (obsid, product_id),
                    FOREIGN KEY (obsid) REFERENCES observations(obsid)
                        ON DELETE CASCADE
                )
            """)
            connection.execute("""
                INSERT INTO products_by_observation
                SELECT product_id, obsid, product_filename, product_type, data_uri,
                       size_bytes, metadata_json, first_seen, last_checked
                FROM products
            """)
            connection.execute("DROP TABLE products")
            connection.execute("ALTER TABLE products_by_observation RENAME TO products")
            connection.execute("CREATE INDEX idx_products_obsid ON products(obsid)")
            connection.execute("UPDATE product_queries SET checked_at = NULL")

        connection.execute("""
            CREATE TABLE IF NOT EXISTS database_metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        connection.execute("""
            INSERT INTO database_metadata (key, value)
            VALUES ('schema_version', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, (str(DATABASE_VERSION),))


# ---------------------------------------------------------------------
# Informations sur la base
# ---------------------------------------------------------------------

def get_database_info() -> dict:
    """
    Retourne quelques informations utiles sur la base.
    """

    with database_connection() as connection:
        version = connection.execute("""
            SELECT value
            FROM database_metadata
            WHERE key = 'schema_version'
        """).fetchone()

        counts = {}

        for table in (
            "searches",
            "observations",
            "search_observations",
            "products",
        ):
            row = connection.execute(
                f"SELECT COUNT(*) FROM {table}"
            ).fetchone()

            counts[table] = row[0]

    return {
        "path": str(DB_PATH),
        "version": int(version["value"]) if version else 0,
        "counts": counts,
    }
# ---------------------------------------------------------------------
# Gestion des recherches
# ---------------------------------------------------------------------

def save_search(
    target: str,
    radius: float,
    mission: str,
    canonical_target: str | None = None,
    ra: float | None = None,
    dec: float | None = None,
) -> int:
    """
    Enregistre une nouvelle recherche et retourne son identifiant.
    """

    from datetime import datetime, timezone

    search_date = datetime.now(timezone.utc).isoformat()

    with database_connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO searches (
                target,
                canonical_target,
                ra,
                dec,
                radius,
                mission,
                search_date,
                last_checked
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                target,
                canonical_target,
                ra,
                dec,
                radius,
                mission,
                search_date,
                search_date,
            ),
        )

        return int(cursor.lastrowid)


# ---------------------------------------------------------------------
# Gestion des observations
# ---------------------------------------------------------------------

def save_observations(
    search_id: int,
    observations: list[dict],
) -> int:
    """
    Enregistre ou actualise les observations et les associe
    à une recherche.

    Une observation déjà connue n'est jamais dupliquée.
    Retourne le nombre d'observations traitées.
    """

    import json
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat()

    with database_connection() as connection:

        for observation in observations:
            obsid = str(observation.get("obsid", "")).strip()

            if not obsid:
                continue

            metadata = json.dumps(
                observation,
                ensure_ascii=False,
                default=str,
            )

            connection.execute(
                """
                INSERT INTO observations (
                    obsid,
                    obs_collection,
                    instrument_name,
                    filters,
                    target_name,
                    s_ra,
                    s_dec,
                    t_min,
                    t_max,
                    calib_level,
                    dataproduct_type,
                    metadata_json,
                    first_seen,
                    last_seen
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

                ON CONFLICT(obsid) DO UPDATE SET
                    obs_collection = excluded.obs_collection,
                    instrument_name = excluded.instrument_name,
                    filters = excluded.filters,
                    target_name = excluded.target_name,
                    s_ra = excluded.s_ra,
                    s_dec = excluded.s_dec,
                    t_min = excluded.t_min,
                    t_max = excluded.t_max,
                    calib_level = excluded.calib_level,
                    dataproduct_type = excluded.dataproduct_type,
                    metadata_json = excluded.metadata_json,
                    last_seen = excluded.last_seen
                """,
                (
                    obsid,
                    observation.get("obs_collection"),
                    observation.get("instrument_name"),
                    observation.get("filters"),
                    observation.get("target_name"),
                    observation.get("s_ra"),
                    observation.get("s_dec"),
                    observation.get("t_min"),
                    observation.get("t_max"),
                    observation.get("calib_level"),
                    observation.get("dataproduct_type"),
                    metadata,
                    now,
                    now,
                ),
            )

            connection.execute(
                """
                INSERT OR IGNORE INTO search_observations (
                    search_id,
                    obsid
                )
                VALUES (?, ?)
                """,
                (search_id, obsid),
            )

        connection.execute(
            """
            UPDATE searches
            SET last_checked = ?
            WHERE id = ?
            """,
            (now, search_id),
        )

    return len(observations)


# ---------------------------------------------------------------------
# Lecture des observations
# ---------------------------------------------------------------------

def get_search_observations(search_id: int) -> list[dict]:
    """
    Retourne les observations associées à une recherche,
    avec leurs métadonnées complètes.
    """

    import json

    with database_connection() as connection:
        rows = connection.execute(
            """
            SELECT o.metadata_json
            FROM observations o
            INNER JOIN search_observations so
                ON so.obsid = o.obsid
            WHERE so.search_id = ?
            ORDER BY o.obsid
            """,
            (search_id,),
        ).fetchall()

    return [
        json.loads(row["metadata_json"])
        for row in rows
    ]
def get_cached_search_observations(
    ra: float,
    dec: float,
    radius: float,
    mission: str,
    max_age_days: int = 7,
) -> list[dict] | None:
    """
    Recherche une ancienne recherche strictement identique
    et encore valide.

    Retourne :
        - une liste d'observations si le cache est valide ;
        - None si aucune recherche compatible n'existe.
    """

    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    expiration = now - timedelta(days=max_age_days)

    with database_connection() as connection:
        row = connection.execute(
            """
            SELECT id, last_checked
            FROM searches
            WHERE ra = ?
              AND dec = ?
              AND radius = ?
              AND mission = ?
              AND last_checked IS NOT NULL
            ORDER BY last_checked DESC
            LIMIT 1
            """,
            (ra, dec, radius, mission),
        ).fetchone()

        if row is None:
            return None

        last_checked = datetime.fromisoformat(row["last_checked"])

        if last_checked.tzinfo is None:
            last_checked = last_checked.replace(tzinfo=timezone.utc)

        if last_checked < expiration:
            return None

        search_id = row["id"]

    return get_search_observations(search_id)

def get_cached_search_by_target(
    target: str,
    mission: str,
    radius: float,
    max_age_days: int = 7,
) -> dict | None:
    """
    Recherche une recherche récente par nom de cible.

    Retourne les coordonnées et les observations si le cache
    est valide, sinon None.
    """

    import json
    from datetime import datetime, timedelta, timezone

    target = target.strip().casefold()

    expiration = datetime.now(timezone.utc) - timedelta(
        days=max_age_days
    )

    with database_connection() as connection:
        rows = connection.execute(
            """
            SELECT *
            FROM searches
            WHERE mission = ?
              AND radius = ?
              AND last_checked IS NOT NULL
            ORDER BY last_checked DESC
            """,
            (mission, radius),
        ).fetchall()

        for row in rows:
            names = {
                str(row["target"] or "").strip().casefold(),
                str(row["canonical_target"] or "").strip().casefold(),
            }

            if target not in names:
                continue

            last_checked = datetime.fromisoformat(row["last_checked"])

            if last_checked.tzinfo is None:
                last_checked = last_checked.replace(
                    tzinfo=timezone.utc
                )

            if last_checked < expiration:
                continue

            observations_rows = connection.execute(
                """
                SELECT o.metadata_json
                FROM observations o
                INNER JOIN search_observations so
                    ON so.obsid = o.obsid
                WHERE so.search_id = ?
                ORDER BY o.obsid
                """,
                (row["id"],),
            ).fetchall()

            return {
                "ra": row["ra"],
                "dec": row["dec"],
                "canonical": row["canonical_target"] or row["target"],
                "observations": [
                    json.loads(item["metadata_json"])
                    for item in observations_rows
                ],
            }

    return None

def get_recent_searches(limit: int = 20) -> list[dict]:
    """
    Retourne les dernières recherches enregistrées.
    """

    with database_connection() as connection:
        rows = connection.execute(
            """
            SELECT *
            FROM searches
            ORDER BY search_date DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return [dict(row) for row in rows]
def get_observation_file_types(
    obsid: str, observation: dict, max_age_days: int = PRODUCT_CACHE_TTL_DAYS,
) -> str | None:
    """Retourne les types mémorisés si l'observation et le délai correspondent."""
    import json
    from datetime import datetime, timedelta, timezone

    metadata = json.dumps(observation, ensure_ascii=False, default=str, sort_keys=True)
    with database_connection() as connection:
        row = connection.execute(
            """SELECT label, checked_at, observation_metadata_json
               FROM observation_file_types WHERE obsid = ?""",
            (str(obsid),),
        ).fetchone()
    if not row or row["observation_metadata_json"] != metadata:
        return None
    checked_at = datetime.fromisoformat(row["checked_at"])
    if checked_at.tzinfo is None:
        raise ValueError(f"Date de cache invalide pour l'observation {obsid}.")
    if checked_at < datetime.now(timezone.utc) - timedelta(days=max_age_days):
        return None
    return row["label"]


def save_observation_file_types(obsid: str, observation: dict, label: str) -> None:
    """Enregistre uniquement le résultat complet de la recherche des types."""
    import json
    from datetime import datetime, timezone

    metadata = json.dumps(observation, ensure_ascii=False, default=str, sort_keys=True)
    with database_connection() as connection:
        connection.execute(
            """INSERT INTO observation_file_types
               (obsid, label, checked_at, observation_metadata_json)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(obsid) DO UPDATE SET
                   label = excluded.label, checked_at = excluded.checked_at,
                   observation_metadata_json = excluded.observation_metadata_json""",
            (str(obsid), label, datetime.now(timezone.utc).isoformat(), metadata),
        )


def get_observation_products(
    obsid: str,
    max_age_days: int = PRODUCT_CACHE_TTL_DAYS,
    *,
    observation: dict | None = None,
) -> list[dict] | None:
    """
    Retourne les produits en cache si la recherche est récente.

    None : cache absent ou expiré.
    []   : recherche réussie, aucun produit exploitable.
    """
    import json
    from datetime import datetime, timedelta, timezone

    with database_connection() as connection:
        query = connection.execute(
            """
            SELECT checked_at, observation_metadata_json
            FROM product_queries
            WHERE obsid = ?
            """,
            (str(obsid),),
        ).fetchone()

        if not query or not query["checked_at"]:
            return None

        if observation is not None:
            metadata = json.dumps(observation, ensure_ascii=False, default=str, sort_keys=True)
            if query["observation_metadata_json"] != metadata:
                return None

        checked_at = datetime.fromisoformat(query["checked_at"])
        if checked_at.tzinfo is None:
            raise ValueError(f"Date de cache invalide pour l'observation {obsid}.")
        expiration = datetime.now(timezone.utc) - timedelta(
            days=max_age_days
        )

        if checked_at < expiration:
            return None

        rows = connection.execute(
            """
            SELECT metadata_json
            FROM products
            WHERE obsid = ?
            """,
            (str(obsid),),
        ).fetchall()

    products = [json.loads(row["metadata_json"]) for row in rows]
    if observation is not None and any(
        not isinstance(product, dict) or str(product.get("_obsid")) != str(obsid)
        for product in products
    ):
        raise ValueError(f"Produits en cache invalides pour l'observation {obsid}.")
    return products


def update_product_size(data_uri: str, size: int) -> int:
    """Met à jour la taille d'un produit pour toutes ses observations en cache."""
    import json

    if not data_uri or size <= 0:
        raise ValueError("URI ou taille de produit invalide.")
    with database_connection() as connection:
        rows = connection.execute(
            "SELECT obsid, product_id, metadata_json FROM products WHERE data_uri = ?",
            (data_uri,),
        ).fetchall()
        for row in rows:
            metadata = json.loads(row["metadata_json"])
            metadata["size"] = size
            connection.execute(
                """UPDATE products SET size_bytes = ?, metadata_json = ?
                   WHERE obsid = ? AND product_id = ?""",
                (size, json.dumps(metadata, ensure_ascii=False, default=str, sort_keys=True),
                 row["obsid"], row["product_id"]),
            )
    return len(rows)


def save_observation_products(
    obsid: str,
    products: list[dict],
    *,
    observation: dict | None = None,
) -> int:
    """
    Enregistre les produits d'une observation.

    Une liste vide signifie que la recherche a réussi
    mais qu'aucun produit exploitable n'a été trouvé.
    """
    import hashlib
    import json
    from datetime import datetime, timezone

    obsid = str(obsid)
    now = datetime.now(timezone.utc).isoformat()
    observation_metadata = (
        json.dumps(observation, ensure_ascii=False, default=str, sort_keys=True)
        if observation is not None else None
    )
    saved = 0
    seen_product_ids = set()

    with database_connection() as connection:
        # Remplacement des produits précédemment enregistrés.
        connection.execute(
            "DELETE FROM products WHERE obsid = ?",
            (obsid,),
        )

        for product in products:
            metadata = json.dumps(
                product,
                ensure_ascii=False,
                default=str,
                sort_keys=True,
            )

            product_id = (
                product.get("productID")
                or product.get("product_id")
                or product.get("dataURI")
            )

            if not product_id:
                product_id = hashlib.sha256(
                    metadata.encode("utf-8")
                ).hexdigest()

            product_id = str(product_id)
            if product_id in seen_product_ids:
                raise ValueError(
                    f"Produit {product_id} dupliqué pour l'observation {obsid}."
                )
            seen_product_ids.add(product_id)

            connection.execute(
                """
                INSERT INTO products (
                    product_id,
                    obsid,
                    product_filename,
                    product_type,
                    data_uri,
                    size_bytes,
                    metadata_json,
                    first_seen,
                    last_checked
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(obsid, product_id) DO UPDATE SET
                    product_filename = excluded.product_filename,
                    product_type = excluded.product_type,
                    data_uri = excluded.data_uri,
                    size_bytes = excluded.size_bytes,
                    metadata_json = excluded.metadata_json,
                    last_checked = excluded.last_checked
                """,
                (
                    product_id,
                    obsid,
                    product.get("productFilename"),
                    product.get("productType"),
                    product.get("dataURI"),
                    product.get("size"),
                    metadata,
                    now,
                    now,
                ),
            )
            saved += 1

        # La recherche est maintenant considérée comme réussie.
        connection.execute(
            """
            INSERT INTO product_queries (
                obsid, checked_at, last_attempt_at, last_error, observation_metadata_json
            )
            VALUES (?, ?, ?, NULL, ?)
            ON CONFLICT(obsid) DO UPDATE SET
                checked_at = excluded.checked_at,
                last_attempt_at = excluded.last_attempt_at,
                last_error = NULL,
                observation_metadata_json = excluded.observation_metadata_json
            """,
            (obsid, now, now, observation_metadata),
        )

    return saved


def mark_product_query_error(
    obsid: str,
    error: str,
) -> None:
    """
    Enregistre une erreur sans effacer le dernier cache réussi.
    """
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat()

    with database_connection() as connection:
        connection.execute(
            """
            INSERT INTO product_queries (
                obsid, checked_at, last_attempt_at, last_error
            )
            VALUES (?, NULL, ?, ?)
            ON CONFLICT(obsid) DO UPDATE SET
                last_attempt_at = excluded.last_attempt_at,
                last_error = excluded.last_error
            """,
            (str(obsid), now, str(error)),
        )