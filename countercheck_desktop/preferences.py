import json
from pathlib import Path
from countercheck_desktop.settings import ROOT

PREFERENCES = ROOT / 'output/desktop_settings.json'


def read_preferences(path=PREFERENCES):
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def select_microphone(devices, preference):
    if preference.get('system_default'):
        return None
    for index, device in enumerate(devices):
        if device['max_input_channels'] and device['name'] == preference.get('name') and device['hostapi'] == preference.get('hostapi'):
            return index
    for index, device in enumerate(devices):
        if device['max_input_channels'] and 'microphone array' in device['name'].lower():
            return index
    return None


def save_microphone(device, path=PREFERENCES):
    value = {'system_default': True} if device is None else {'name': device['name'], 'hostapi': device['hostapi']}
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps({'microphone': value}, indent=2), encoding='utf-8')
    temporary.replace(target)
