"""Bulanıklık bileşeninin efekt zincirlerini (pipelines, a{sa{sv}}) okur ve yazar."""

from gi.repository import GLib

BLUR_EFFECT = "dual_kawase_blur"
DEFAULT_PIPELINE = "pipeline_default"


def read(pipelines, parameter, fallback):
    """Varsayılan zincirdeki değer; orada yoksa bulunan ilk değer."""
    values = pipelines.unpack()
    for name in sorted(values, key=lambda name: name != DEFAULT_PIPELINE):
        for effect in values[name].get("effects", ()):
            if effect.get("type") == BLUR_EFFECT and parameter in effect.get("params", {}):
                return effect["params"][parameter]
    return fallback


def write(pipelines, parameter, number):
    """Tüm bulanıklık efektlerinde parametreyi değiştirir, geri kalanı korur."""
    result = {}
    for name, pipeline in _entries(pipelines).items():
        pipeline = _entries(pipeline)
        effects = pipeline.get("effects")
        if effects is not None and effects.is_of_type(GLib.VariantType("av")):
            pipeline["effects"] = GLib.Variant("av", [
                _changed(effects.get_child_value(i).get_variant(), parameter, number)
                for i in range(effects.n_children())])
        result[name] = pipeline
    return GLib.Variant("a{sa{sv}}", result)


def _changed(effect, parameter, number):
    if not effect.is_of_type(GLib.VariantType("a{sv}")):
        return effect
    entries = _entries(effect)
    if "type" not in entries or entries["type"].unpack() != BLUR_EFFECT:
        return effect
    params = _entries(entries["params"]) if "params" in entries else {}
    old = params.get(parameter)
    kind = old.get_type_string() if old else ("d" if parameter == "brightness" else "i")
    params[parameter] = GLib.Variant(kind, int(round(number)) if kind == "i" else number)
    entries["params"] = GLib.Variant("a{sv}", params)
    return GLib.Variant("a{sv}", entries)


def _entries(dictionary):
    """Sözlüğün değerlerini GVariant türlerini bozmadan verir."""
    result = {}
    for index in range(dictionary.n_children()):
        entry = dictionary.get_child_value(index)
        value = entry.get_child_value(1)
        result[entry.get_child_value(0).get_string()] = \
            value.get_variant() if value.get_type_string() == "v" else value
    return result
