"""Names and starting demand for Indian and Nepalese customers.

Demand here is desk research, not measured sales: it only nudges the order of
suggestions and never outweighs rotation, season or the grower's own choice.
"""

TARGET_MARKETS = {"south_asian": "Indijski in nepalski kupci"}

# crop: (English, Nepali, romanised Nepali, Hindi, romanised Hindi)
_NAMES = {
    "Špinača": ("Spinach", "पालुङ्गो साग", "Palungo saag", "पालक", "Palak"),
    "Palak": ("Indian spinach", "पालुङ्गो साग", "Palungo saag", "पालक", "Palak"),
    "Azijska gorčica": ("Mustard greens", "रायोको साग", "Rayo ko saag", "सरसों का साग", "Sarson ka saag"),
    "Redkev za liste": ("Radish greens", "मुलाको साग", "Mula ko saag", "मूली के पत्ते", "Mooli ke patte"),
    "Daikon": ("White radish", "मुला", "Mula", "मूली", "Mooli"),
    "Methi": ("Fenugreek greens", "मेथीको साग", "Methi ko saag", "मेथी", "Methi"),
    "Koriander": ("Coriander leaves", "धनियाँ", "Dhaniya", "धनिया", "Dhaniya"),
    "Listni amarant": ("Amaranth greens", "लट्टेको साग", "Latte ko saag", "चौलाई", "Chaulai"),
    "Metlika": ("Lamb's quarters", "बेथेको साग", "Bethe ko saag", "बथुआ", "Bathua"),
    "Malabarska špinača": ("Malabar spinach", "पोई साग", "Poi saag", "पोई साग", "Poi saag"),
    "Taro": ("Taro", "पिँडालु", "Pindalu", "अरबी", "Arbi"),
    "Bamija": ("Okra", "भिन्डी", "Bhindi", "भिंडी", "Bhindi"),
    "Karela": ("Bitter gourd", "तीते करेला", "Tite karela", "करेला", "Karela"),
    "Lauki": ("Bottle gourd", "लौका", "Lauka", "लौकी", "Lauki"),
    "Rebrasta bučka": ("Ridge gourd", "पाटे घिरौंला", "Pate ghiraula", "तोरई", "Torai"),
    "Gobasta bučka": ("Sponge gourd", "घिरौंला", "Ghiraula", "नेनुआ", "Nenua"),
    "Chichinda": ("Snake gourd", "चिचिन्डो", "Chichindo", "चिचिंडा", "Chichinda"),
    "Voščena buča": ("Ash gourd", "कुभिन्डो", "Kubhindo", "पेठा", "Petha"),
    "Indijski jajčevec": ("Eggplant", "भन्टा", "Bhanta", "बैंगन", "Baingan"),
    "Indijski čili": ("Green chilli", "खुर्सानी", "Khursani", "हरी मिर्च", "Hari mirch"),
    "Nepalski zeleni čili": ("Green chilli", "खुर्सानी", "Khursani", "हरी मिर्च", "Hari mirch"),
}
CROP_NAMES = {crop: dict(zip(("en", "ne", "ne_latin", "hi", "hi_latin"), names)) for crop, names in _NAMES.items()}

# Leafy greens suit one cut and resowing; warm fruit crops are uncertain outdoors in Slovenia.
_LEAVES = {"Špinača", "Palak", "Azijska gorčica", "Redkev za liste", "Methi", "Koriander", "Listni amarant"}
_FRUITS = {"Bamija", "Karela", "Lauki", "Indijski čili", "Nepalski zeleni čili", "Indijski jajčevec",
           "Rebrasta bučka", "Gobasta bučka"}

SEASON_PRESETS = (
    {"key": "cool", "label": "Pomlad in jesen", "crops": [
        "Palak", "Špinača", "Azijska gorčica", "Redkev za liste", "Methi", "Koriander",
        "Baby leaf listna solata", "Solata", "Rukola"]},
    {"key": "warm", "label": "Poletje", "crops": [
        "Listni amarant", "Koriander", "Bamija", "Karela", "Lauki", "Indijski čili"]},
)


def market_bonus(market: str | None, crop_name: str, location: str | None = None) -> tuple[int, str | None]:
    if market != "south_asian":
        return 0, None
    if crop_name in _LEAVES:
        return 15, "Raziskava trga: listi, ki jih kuhajo indijski in nepalski kupci. Izhodišče, ne izmerjena prodaja."
    if crop_name in _FRUITS:
        if location == "protected":
            return 15, "Raziskava trga: iskana indijska in nepalska zelenjava. Izhodišče, ne izmerjena prodaja."
        return 5, "Raziskava trga: iskana indijska in nepalska zelenjava, na prostem pa je pridelek negotov."
    return 0, None


def apply_market(result: dict, market: str | None, crop_name: str, location: str | None = None) -> None:
    bonus, reason = market_bonus(market, crop_name, location)
    if bonus:
        result["score"] += bonus
        result["reasons"].append(reason)
