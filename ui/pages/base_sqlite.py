import sqlite3
from contextlib import closing

import pandas as pd
import streamlit as st

from core import database


PAGE_SIZE = 50


def open_read_only_database():
    uri = f"{database.DB_PATH.resolve().as_uri()}?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=30)


def render():
    st.title("🗄️ Base SQLite")
    st.caption(f"Consultation en lecture seule : {database.DB_PATH}")
    try:
        with closing(open_read_only_database()) as connection:
            tables = [
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND substr(name, 1, 7) != 'sqlite_' "
                    "ORDER BY name"
                )
            ]
            if not tables:
                st.info("La base ne contient aucune table.")
                return

            table = st.selectbox("Table", tables, width=360)
            identifier = '"' + table.replace('"', '""') + '"'
            total = connection.execute(f"SELECT COUNT(*) FROM {identifier}").fetchone()[0]
            pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
            page_key = f"sqlite_table_page_{table}"
            if st.session_state.get(page_key, 1) > pages:
                st.session_state[page_key] = pages
            page = st.number_input(
                "Page", min_value=1, max_value=pages, value=1, step=1,
                key=page_key, width=160,
            )
            st.caption(f"{total} ligne(s) · page {page} sur {pages} · {PAGE_SIZE} lignes par page")
            cursor = connection.execute(
                f"SELECT * FROM {identifier} LIMIT ? OFFSET ?",
                (PAGE_SIZE, (page - 1) * PAGE_SIZE),
            )
            columns = [column[0] for column in cursor.description]
            rows = [
                [value.hex() if isinstance(value, bytes) else str(value) if value is not None else None
                 for value in row]
                for row in cursor.fetchall()
            ]
    except (OSError, sqlite3.Error) as exc:
        st.error(f"Impossible de consulter la base SQLite : {exc}")
        return

    st.dataframe(pd.DataFrame(rows, columns=columns), hide_index=True, width="stretch")
    st.caption("Les valeurs NULL sont vides ; les données binaires sont affichées en hexadécimal.")


if __name__ == "__main__":
    render()
