import json
import os
from typing import Dict, List, Any

# devCt: carga los json de canales de tracking (tiendas y agentes)
def _loadTrackingFile(fileName: str) -> List[Dict[str, Any]]:
    jsonPath = os.path.join(os.path.dirname(__file__), "..", "data", fileName)
    if not os.path.exists(jsonPath):
        # fallback si corre desde otra ruta
        jsonPath = os.path.join(os.getcwd(), "src", "data", fileName)
    if not os.path.exists(jsonPath):
        jsonPath = os.path.join(os.getcwd(), "context", fileName)

    if os.path.exists(jsonPath):
        with open(jsonPath, "r", encoding="utf-8") as f:
            return json.load(f)
    return []

def getTrackingChannelsList() -> List[Dict[str, Any]]:
    return _loadTrackingFile("tracking_channels.json") + _loadTrackingFile("tracking_channels_agentes.json")

# devCt: retorna diccionario asociativo ceco -> canales_activos para busqueda rapida o(1)
def getTrackingChannelsMap() -> Dict[str, int]:
    records = getTrackingChannelsList()
    return {str(item["ceco"]).strip(): int(item.get("canales_activos", 0)) for item in records}
