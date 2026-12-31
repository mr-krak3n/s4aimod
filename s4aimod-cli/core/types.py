"""Registry of resource types: id <-> short name, class and extension.

Tuning ids are not listed by hand: they are fnv32(name) except for a few
historical exceptions.
"""

import re

from .errors import S4Error
from .hashing import fnv32

_TUNING = """posture slot_type object_state recipe game_ruleset statistic mood buff trait
slot_type_set pie_menu_category aspiration aspiration_category aspiration_track objective tutorial
tutorial_tip career snippet interaction achievement achievement_category achievement_reward
achievement_collection service_npc venue reward test_based_score maxis_lot lot_tuning region walk_by
object animation balloon action object_part situation situation_job situation_goal situation_goal_set
strategy sim_filter topic sim_template subroot social_group tag_set template_chooser zone_director
role_state career_level career_track career_event broadcaster away_action royalty detective_clue
bucks_perk club_seed club_interaction_group drama_node ensemble business street open_street_director
zone_modifier user_interface_info call_to_action sickness breed cas_menu_item cas_menu
relationship_lock household_milestone conditional_layer season holiday_definition holiday_tradition
weather_event weather_forecast lot_decoration lot_decoration_preset career_gig headline rabbit_hole
narrative spell cas_stories_question cas_stories_answer cas_stories_trait_chooser
university_course_data university_major university university_course_schedule sim_info_fixup
cas_preference_category cas_preference_item story_arc story_chapter lunar_cycle clan clan_value whim
developmental_milestone account_reward small_business_seed small_business_binary cheat_sheet
dynasty_seed""".split()

# name -> id for the tuning types whose id is not fnv32(name)
_TUNING_EXTRA = {
    "tuning": 0x03B33DDF, "static_commodity": 0x51077643, "relationship_bit": 0x0904DF10,
    "notebook_entry": 0x9902FA76, "story_progression_action": 0xBE04173A,
}

TUNING = {fnv32(n): n for n in _TUNING}
TUNING.update({v: k for k, v in _TUNING_EXTRA.items()})
TUNING_IDS = {v: k for k, v in TUNING.items()}

STBL, SIMDATA, CASP, OBJD, COBJ = 0x220557DA, 0x545AC67A, 0x034AEECB, 0xC0DB5AE7, 0x319E4F1D
DST, RLE2, RLES, LRLE = 0x00B2D882, 0x3453CF95, 0xBA856C78, 0x2BC04EDF
NAMEMAP, COMBINED_TUNING, GENERIC_XML = 0x0166038C, 0x62E94D38, 0x0333406C
MANIFEST = 0x7FB6AD8A

# id: (name, class, extension)
_BINARY = {
    STBL: ("stbl", "stbl", "stbl"),
    SIMDATA: ("simdata", "simdata", "simdata"),
    CASP: ("cas_part", "casp", "casp"),
    OBJD: ("object_definition", "objd", "objd"),
    COBJ: ("object_catalog", "cobj", "cobj"),
    NAMEMAP: ("name_map", "namemap", "nmap"),
    COMBINED_TUNING: ("combined_tuning", "raw", "bin"),
    GENERIC_XML: ("xml", "xml", "xml"),
    0xF3ABFF3C: ("cas_modifier_tuning", "xml", "xml"),
    0x62ECC59A: ("scaleform_gfx", "raw", "gfx"),
    DST: ("dst_image", "image", "dds"),
    RLE2: ("rle2_image", "image", "rle2"),
    RLES: ("rles_image", "image", "rles"),
    LRLE: ("lrle_image", "image", "lrle"),
    0xB6C8B6A0: ("dds_image", "image", "dds"),
    0x2F7D0004: ("png_image", "image", "png"),
    0x3C1AF1F2: ("cas_part_thumbnail", "image", "jpg"),
    0x3C2A8647: ("buy_build_thumbnail", "image", "jpg"),
    0x5B282D45: ("cas_preset_thumbnail", "image", "jpg"),
    0x015A1849: ("geometry", "raw", "geom"),
    0x01661233: ("model", "raw", "modl"),
    0x01D10F34: ("model_lod", "raw", "mlod"),
    0x01D0E75D: ("material_definition", "raw", "matd"),
    0x02019972: ("material_set", "raw", "mtst"),
    0x81CA1A10: ("cutout_info_table", "raw", "mtbl"),
    0x8EAF13DE: ("rig", "raw", "rig"),
    0xD382BF57: ("footprint", "raw", "ftpt"),
    0xD3044521: ("slot", "raw", "rslt"),
    0x03B4C61D: ("light", "raw", "lite"),
    0x6B20C4F3: ("clip", "raw", "clip"),
    0xBC4A5044: ("clip_header", "raw", "cliphdr"),
    0x02D5DF13: ("animation_state_machine", "raw", "jazz"),
    0x0355E0A6: ("bone_pose", "raw", "bond"),
    0x067CAA11: ("blend_geometry", "raw", "bgeo"),
    0xDB43E069: ("deformer_map", "raw", "dmap"),
    0x8B18FF6E: ("cas_hotspot", "raw", "hotspot"),
    0xC5F6763E: ("sim_modifier", "raw", "smod"),
    0x9D1AB874: ("sculpt", "raw", "sculpt"),
    0x0354796A: ("skintone", "raw", "tone"),
    0xEAA32ADD: ("cas_preset", "raw", "caspreset"),
    0x71BDB8A2: ("styled_look", "raw", "stlk"),
    0xAC16FBEC: ("region_map", "raw", "rmap"),
    0x01A527DB: ("audio_vocals", "audio", "snr"),
    0x01EEF63A: ("audio_effects", "audio", "sns"),
    0xFD04E3BE: ("audio_configuration", "raw", "propx"),
    0x1B25A024: ("sound_properties", "raw", "soundprop"),
    0x4115F9D5: ("sound_mix_properties", "raw", "mixprop"),
    0xC202C770: ("music_data", "raw", "trax"),
    0xD2DC5BAD: ("ambience", "raw", "ambience"),
    0x73CB32C2: ("voice_effect", "raw", "voicefx"),
    0x1B192049: ("visual_effects", "raw", "swb"),
    0x1B19204A: ("visual_effects_instance_map", "raw", "vfxmap"),
    0x16CA6BC4: ("thumbnail_camera", "raw", "tcam"),
    0x9063660D: ("terrain_data", "raw", "terrain"),
    0xFF56010C: ("object_catalog_set", "raw", "cobjset"),
    0xB4F762C9: ("floor_pattern", "raw", "cflr"),
    0xD5F0F921: ("wall_pattern", "raw", "cwal"),
    0x276CA4B9: ("truetype_font", "raw", "ttf"),
    0x25796DCA: ("opentype_font", "raw", "otf"),
    MANIFEST: ("merged_manifest", "raw", "manifest"),
}
BY_NAME = {v[0]: k for k, v in _BINARY.items()}
BY_NAME.update(TUNING_IDS)
KINDS = ["tuning", "xml", "stbl", "simdata", "casp", "objd", "cobj", "namemap", "image", "audio", "raw"]


def name(tid):
    return TUNING.get(tid) or (_BINARY[tid][0] if tid in _BINARY else None)


def kind(tid):
    if tid in TUNING:
        return "tuning"
    return _BINARY[tid][1] if tid in _BINARY else "raw"


def ext(tid):
    if tid in TUNING:
        return "xml"
    return _BINARY[tid][2] if tid in _BINARY else "bin"


def fields(tid):
    """Fields with which all outputs describe the type of a resource."""
    return {"type": name(tid), "kind": kind(tid)}


def parse(text):
    """Accepts a type name or its hexadecimal id (with or without 0x)."""
    t = text.strip().lower()
    if t in BY_NAME:
        return BY_NAME[t]
    if re.fullmatch(r"(0x)?[0-9a-f]{1,8}", t):
        return int(t, 16)
    raise S4Error("BAD_VALUE", f"tipo de recurso desconocido: {text}",
                  hint="usa `s4aimod-cli types` o un id hexadecimal")


def table():
    rows = [(k, *v) for k, v in _BINARY.items()] + [(k, n, "tuning", "xml") for k, n in TUNING.items()]
    return [{"id": f"{k:08X}", "name": n, "kind": c, "ext": e} for k, n, c, e in sorted(rows)]


def simdata_group(tuning_type):
    """Group carried by the SimData associated with a tuning of this type."""
    return tuning_type & 0xFFFF00 | (tuning_type >> 24) ^ (tuning_type & 0xFF)
