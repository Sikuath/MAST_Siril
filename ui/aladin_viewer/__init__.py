from pathlib import Path

import streamlit.components.v1 as components


def declare_aladin_viewer():
    return components.declare_component("aladin_viewer", path=Path(__file__).parent)
