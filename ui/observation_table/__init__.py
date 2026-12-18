from pathlib import Path

import streamlit.components.v1 as components


def declare_observation_table():
    return components.declare_component("observation_table", path=Path(__file__).parent)
