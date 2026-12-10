"""Per-message language detection for the 10 regional languages in the retailer data, plus English/Hinglish.

The brief says to talk in the retailer's PREFERRED language, and Retailer_Master.Preferred_Language has
10 values (Hindi 30, Tamil 15, Gujarati/Marathi/Telugu 10 each, Assamese/Bengali/Kannada/Malayalam/Odia 5
each). Claude writes all of these natively, so they are all supported. This module only decides which
language is being spoken so Python can track it (heuristic, deterministic, no model call):

* non-Latin script -> that script's language (Bengali script is shared by Bengali and Assamese, and
  Devanagari by Hindi and Marathi; the retailer's preferred language breaks those ties);
* Roman script -> Hindi / English / Hinglish from function words, else None = "not enough evidence,
  keep the current language" (Roman-script Tamil, Telugu etc. cannot be detected; the prompt tells the
  model to mirror the retailer, and the preferred language is the starting point);
* scripts outside the supported set (e.g. Gurmukhi, Arabic/Urdu) -> unsupported -> offer a human callback.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

HI, EN, HINGLISH = "hi", "en", "hinglish"
LANGUAGE_NAMES: dict[str, str] = {
    HI: "Hindi", EN: "English", HINGLISH: "Hinglish", "mr": "Marathi", "gu": "Gujarati", "ta": "Tamil",
    "te": "Telugu", "kn": "Kannada", "ml": "Malayalam", "bn": "Bengali", "as": "Assamese", "or": "Odia"}
PREFERRED_TO_CODE: dict[str, str] = {
    "hindi": HI, "english": EN, "marathi": "mr", "gujarati": "gu", "tamil": "ta", "telugu": "te",
    "kannada": "kn", "malayalam": "ml", "bengali": "bn", "assamese": "as", "odia": "or"}
SUPPORTED_LANGUAGES: frozenset[str] = frozenset(LANGUAGE_NAMES)
REGIONAL: frozenset[str] = SUPPORTED_LANGUAGES - {HI, EN, HINGLISH}


def language_from_preference(preferred: str | None) -> str:
    """Map Retailer_Master.Preferred_Language ('Tamil') to a code; unknown/empty -> Hinglish."""
    return PREFERRED_TO_CODE.get((preferred or "").strip().casefold(), HINGLISH)


_HINDI_WORDS = frozenset("""haan han haa nahi nahin kya hai hain ho hoon hu chahiye chahie bhejo bhej dijiye dijiyega
kijiye karo kar karna dena de dedo ji theek thik accha achha mujhe mereko aap aapka apka tum ka ki ke ko mein se pe bhi
abhi baad kal aaj ruko rukiye kitna kitne kitni thoda zyada jyada kam tel bada badi chhota chhoti dukaan dukan maal
lagta wala wali tha thi raha rahi rahe bolo bataiye batao samajh dhanyavaad shukriya namaste namaskar mat kuch sab
sirf pehle phir wahi jaisa liye toh yeh ye woh wo jo kyun kyon kaise kab kahan lena lo lijiye bhaiya saab sahab
pichhli pichli baar aapne maine humne hum humein humko apna aapki dobara bilkul pakka mangwana mangwa chahta chahti
chahte karein kariye karunga karungi karenge dikhao bataoge milega milegi hoga hogi hua hui nahin""".split())
_ENGLISH_WORDS = frozenset("""i you the is are was were want need please order send yes no can could would will my me we our
your what how much many price stock available deliver confirm change cancel thanks thank hello with for and of this that
it not dont call again later busy quantity small big bottle packs pieces more less have has did give bring tomorrow
today now wait speak talk english human representative sure okay prefer instead add remove total summary read""".split())

# script -> (range, code). Bengali script is shared with Assamese; resolved by preference below.
_SCRIPT_RANGES = {
    "Tamil": ((0x0B80, 0x0BFF), "ta"), "Telugu": ((0x0C00, 0x0C7F), "te"), "Kannada": ((0x0C80, 0x0CFF), "kn"),
    "Malayalam": ((0x0D00, 0x0D7F), "ml"), "Gujarati": ((0x0A80, 0x0AFF), "gu"), "Bengali": ((0x0980, 0x09FF), "bn"),
    "Odia": ((0x0B00, 0x0B7F), "or"),
}
# Scripts we do NOT support (no Marico retailer prefers them).
_UNSUPPORTED_SCRIPTS = {"Punjabi (Gurmukhi)": (0x0A00, 0x0A7F), "Arabic/Urdu": (0x0600, 0x06FF),
                        "Chinese/Japanese/Korean": (0x3040, 0x9FFF), "Cyrillic": (0x0400, 0x04FF)}
_DEVANAGARI = (0x0900, 0x097F)


@dataclass(frozen=True)
class LanguageDetection:
    """language: hi | en | hinglish | unsupported | None (too little evidence - keep the current language)."""

    language: str | None
    script: str                    # latin | devanagari | other
    supported: bool = True
    unsupported_name: str | None = None
    hindi_hits: int = 0
    english_hits: int = 0


def detect_language(text: str, preferred: str | None = None) -> LanguageDetection:
    """Classify one retailer message. ``preferred`` is the retailer's Preferred_Language code (tie-breaker)."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return LanguageDetection(None, "latin")
    for name, (lo, hi) in _UNSUPPORTED_SCRIPTS.items():
        if sum(lo <= ord(c) <= hi for c in letters) >= 2:
            return LanguageDetection("unsupported", "other", False, name)
    for name, ((lo, hi), code) in _SCRIPT_RANGES.items():
        if sum(lo <= ord(c) <= hi for c in letters) >= 2:
            if code == "bn" and preferred == "as":
                code = "as"                      # Assamese uses the Bengali script
            return LanguageDetection(code, "native")
    deva = sum(_DEVANAGARI[0] <= ord(c) <= _DEVANAGARI[1] for c in letters)
    tokens = re.findall(r"[a-z']+", text.lower())
    h = sum(t in _HINDI_WORDS for t in tokens)
    e = sum(t in _ENGLISH_WORDS for t in tokens)
    if deva / len(letters) > 0.5:
        if preferred == "mr":
            return LanguageDetection("mr", "devanagari", True, None, h, e)   # shared script: trust the profile
        return LanguageDetection(HINGLISH if e >= 2 else HI, "devanagari", True, None, h, e)
    if deva:
        return LanguageDetection(HINGLISH, "devanagari", True, None, h, e)
    total = h + e
    if total < 2:
        return LanguageDetection(None, "latin", True, None, h, e)
    if h and e and min(h, e) / total >= 0.25:
        return LanguageDetection(HINGLISH, "latin", True, None, h, e)
    return LanguageDetection(HI if h > e else EN, "latin", True, None, h, e)


def reply_style(language: str, script: str = "latin") -> str:
    """Instruction for the model about how to answer in the current conversation language."""
    if language == EN:
        return "Reply in simple, polite English."
    if language == HI and script == "devanagari":
        return "Reply in Hindi written in Devanagari script, polite, using 'ji'."
    if language == HI:
        return "Reply in Hindi written in Roman script (e.g. 'Ji, bataiye'), polite, using 'ji'."
    if language in REGIONAL:
        name = LANGUAGE_NAMES[language]
        return (f"Reply in {name}, in {name} script (or Roman script if the retailer writes that way), polite and "
                f"simple, 1-2 short sentences. Keep brand names, product names and numbers as they are.")
    return "Reply in natural Hinglish (Hindi-English mix in Roman script), polite, using 'ji'."


UNSUPPORTED_OFFER = (
    "Maaf kijiye ji, main yeh bhasha abhi nahi samajh paa raha. / Sorry, I cannot speak this language yet. "
    "Kya main hamare representative se aapko callback arrange kar doon? / Shall I arrange a callback from our representative?")
UNSUPPORTED_CLOSE = (
    "Theek hai ji, main representative se callback arrange kar raha hoon. Dhanyavaad! / "
    "Okay, I am arranging a callback from our representative. Thank you!")

_EN_DNC = "Understood, we will not call you again. Sorry for the inconvenience. Thank you!"
_EN_FALLBACK = "I'm sorry, we are having a technical problem right now. Our representative will call you back soon. Thank you!"
_EN_CLOSED = "This call has ended. Thank you!"

# Deterministic messages used when the model must NOT be asked (DNC, API failure, closed call).
# Regional entries are native-language text followed by English so the message is safe if a phrase is off.
_NATIVE: dict[str, tuple[str, str, str]] = {   # code -> (dnc, fallback, closed)
    "mr": ("ठीक आहे, आम्ही तुम्हाला पुन्हा फोन करणार नाही. त्रासाबद्दल क्षमस्व. धन्यवाद!",
           "क्षमस्व, सध्या तांत्रिक अडचण आहे. आमचे प्रतिनिधी लवकरच तुम्हाला फोन करतील. धन्यवाद!", "हा कॉल संपला आहे. धन्यवाद!"),
    "gu": ("ઠીક છે, અમે તમને ફરી ફોન કરીશું નહીં. અસુવિધા બદલ માફ કરશો. આભાર!",
           "માફ કરશો, હાલ તકનીકી સમસ્યા છે. અમારા પ્રતિનિધિ જલ્દી તમને ફોન કરશે. આભાર!", "આ કૉલ પૂરો થઈ ગયો છે. આભાર!"),
    "ta": ("புரிந்தது, இனி உங்களை அழைக்க மாட்டோம். சிரமத்திற்கு மன்னிக்கவும். நன்றி!",
           "மன்னிக்கவும், இப்போது தொழில்நுட்பக் கோளாறு உள்ளது. எங்கள் பிரதிநிதி விரைவில் உங்களை அழைப்பார். நன்றி!", "இந்த அழைப்பு முடிந்துவிட்டது. நன்றி!"),
    "te": ("అర్థమైంది, మేము మీకు మళ్లీ కాల్ చేయము. అసౌకర్యానికి క్షమించండి. ధన్యవాదాలు!",
           "క్షమించండి, ప్రస్తుతం సాంకేతిక సమస్య ఉంది. మా ప్రతినిధి త్వరలో మీకు కాల్ చేస్తారు. ధన్యవాదాలు!", "ఈ కాల్ ముగిసింది. ధన్యవాదాలు!"),
    "kn": ("ಅರ್ಥವಾಯಿತು, ನಾವು ನಿಮಗೆ ಮತ್ತೆ ಕರೆ ಮಾಡುವುದಿಲ್ಲ. ಅನಾನುಕೂಲಕ್ಕೆ ಕ್ಷಮಿಸಿ. ಧನ್ಯವಾದಗಳು!",
           "ಕ್ಷಮಿಸಿ, ಈಗ ತಾಂತ್ರಿಕ ಸಮಸ್ಯೆ ಇದೆ. ನಮ್ಮ ಪ್ರತಿನಿಧಿ ಶೀಘ್ರದಲ್ಲೇ ನಿಮಗೆ ಕರೆ ಮಾಡುತ್ತಾರೆ. ಧನ್ಯವಾದಗಳು!", "ಈ ಕರೆ ಮುಗಿದಿದೆ. ಧನ್ಯವಾದಗಳು!"),
    "ml": ("മനസ്സിലായി, ഞങ്ങൾ ഇനി നിങ്ങളെ വിളിക്കില്ല. അസൗകര്യത്തിന് ക്ഷമിക്കണം. നന്ദി!",
           "ക്ഷമിക്കണം, ഇപ്പോൾ സാങ്കേതിക തകരാറുണ്ട്. ഞങ്ങളുടെ പ്രതിനിധി ഉടൻ വിളിക്കും. നന്ദി!", "ഈ കോൾ അവസാനിച്ചു. നന്ദി!"),
    "bn": ("বুঝেছি, আমরা আর আপনাকে ফোন করব না। অসুবিধার জন্য দুঃখিত। ধন্যবাদ!",
           "দুঃখিত, এখন একটি প্রযুক্তিগত সমস্যা হচ্ছে। আমাদের প্রতিনিধি শীঘ্রই আপনাকে ফোন করবেন। ধন্যবাদ!", "এই কল শেষ হয়েছে। ধন্যবাদ!"),
    "as": ("বুজিলোঁ, আমি আপোনাক আৰু ফোন নকৰোঁ। অসুবিধাৰ বাবে দুঃখিত। ধন্যবাদ!",
           "দুঃখিত, এতিয়া প্ৰযুক্তিগত সমস্যা হৈছে। আমাৰ প্ৰতিনিধিয়ে সোনকালে আপোনাক ফোন কৰিব। ধন্যবাদ!", "এই কল শেষ হৈছে। ধন্যবাদ!"),
    "or": ("ବୁଝିଲି, ଆମେ ଆପଣଙ୍କୁ ଆଉ ଫୋନ କରିବୁ ନାହିଁ। ଅସୁବିଧା ପାଇଁ କ୍ଷମା କରିବେ। ଧନ୍ୟବାଦ!",
           "କ୍ଷମା କରିବେ, ବର୍ତ୍ତମାନ ଏକ ଯାନ୍ତ୍ରିକ ସମସ୍ୟା ଅଛି। ଆମର ପ୍ରତିନିଧି ଶୀଘ୍ର ଆପଣଙ୍କୁ ଫୋନ କରିବେ। ଧନ୍ୟବାଦ!", "ଏହି କଲ ଶେଷ ହୋଇଛି। ଧନ୍ୟବାଦ!"),
}


def _table(idx: int, hi: str, hinglish: str, en: str) -> dict[str, str]:
    out = {HI: hi, HINGLISH: hinglish, EN: en}
    en_text = (_EN_DNC, _EN_FALLBACK, _EN_CLOSED)[idx]
    for code, texts in _NATIVE.items():
        out[code] = f"{texts[idx]} / {en_text}"
    return out


# Polite identity clarification (attempts 1..3) and the offer made when the name could not be verified.
# Devanagari for Hindi when the retailer writes/speaks Devanagari, Roman otherwise; English fallback for all other languages.
IDENTITY_CLARIFY: dict[str, tuple[str, str, str]] = {
    "hi_devanagari": ("माफ़ कीजिए जी, मैं आपकी दुकान का नाम ठीक से समझ नहीं पाया। क्या आप एक बार फिर नाम बता सकते हैं?",
                      "कोई बात नहीं जी। कृपया अपनी दुकान या अपना नाम धीरे-धीरे एक बार और बता दीजिए।",
                      "धन्यवाद जी। आख़िरी बार, कृपया दुकान का पूरा नाम बताइए, जैसे बोर्ड पर लिखा है।"),
    HI: ("Maaf kijiye ji, main aapki dukaan ka naam theek se samajh nahi paaya. Kya aap ek baar phir naam bata sakte hain?",
         "Koi baat nahi ji. Kripya apni dukaan ya apna naam dheere-dheere ek baar aur bata dijiye.",
         "Dhanyavaad ji. Aakhri baar, kripya dukaan ka poora naam bataiye, jaise board par likha hai."),
    HINGLISH: ("Sorry ji, main aapki shop ka naam theek se samajh nahi paaya. Kya aap ek baar phir naam bata sakte hain?",
               "Koi baat nahi ji. Please apni shop ya apna naam slowly ek baar aur bata dijiye.",
               "Thank you ji. Last time, please shop ka poora naam bataiye, jaise board par likha hai."),
    EN: ("Sorry, I could not catch the shop name clearly. Could you please say it once more?",
         "No problem. Please say the shop or owner name slowly one more time.",
         "Thank you. One last time, please tell me the full shop name as written on the board."),
}
IDENTITY_UNRESOLVED_OFFER: dict[str, str] = {
    "hi_devanagari": "कोई बात नहीं जी। मैं आपकी कोई जानकारी साझा नहीं कर रहा। क्या आप चाहेंगे कि हमारा प्रतिनिधि आपसे बात करके पहचान की पुष्टि कर ले, या मैं बाद में आपको दोबारा कॉल करूँ?",
    HI: "Koi baat nahi ji. Main aapki koi jaankari share nahi kar raha. Kya aap chahenge ki hamare representative aapse baat karke pehchaan confirm kar lein, ya main baad mein dobara call karoon?",
    HINGLISH: "Koi baat nahi ji. Main aapki koi information share nahi kar raha. Kya aap chahenge ki hamare representative aapse baat karke verify kar lein, ya main baad mein dobara call karoon?",
    EN: "No problem. I am not sharing any information. Would you like our representative to speak with you to verify, or shall I call back later?",
}


def identity_clarify_prompt(language: str, script: str, attempt: int) -> str:
    """Deterministic polite request to repeat the shop name (attempt 1-based, capped at 3)."""
    key = "hi_devanagari" if language == HI and script == "devanagari" else (language if language in (HI, HINGLISH) else EN)
    return IDENTITY_CLARIFY[key][min(max(attempt, 1), 3) - 1]


def identity_unresolved_offer(language: str, script: str) -> str:
    key = "hi_devanagari" if language == HI and script == "devanagari" else (language if language in (HI, HINGLISH) else EN)
    return IDENTITY_UNRESOLVED_OFFER[key]


DNC_CLOSE: dict[str, str] = _table(
    0, "Bilkul ji, hum aapko dobara call nahi karenge. Asuvidha ke liye kshama kijiye. Dhanyavaad!",
    "Bilkul ji, hum aapko dobara call nahi karenge. Sorry for the trouble. Thank you!", _EN_DNC)
FALLBACKS: dict[str, str] = _table(
    1, "Maaf kijiye ji, abhi thodi technical dikkat aa rahi hai. Hamare representative aapko jaldi call karenge. Dhanyavaad!",
    "Sorry ji, abhi thodi technical problem aa rahi hai. Hamare representative aapko jaldi call karenge. Thank you!", _EN_FALLBACK)
CLOSED_REPLY: dict[str, str] = _table(
    2, "Yeh call samapt ho chuki hai ji. Dhanyavaad!", "Yeh call end ho chuki hai ji. Thank you!", _EN_CLOSED)


def canned(table: dict[str, str], language: str) -> str:
    """Pick a deterministic message for the language (English if unknown)."""
    return table.get(language, table[EN])


# Reply when a retailer asks to cancel an already CONFIRMED order. It never says the order is cancelled.
_CANCEL_EN = ("Understood. Your order {oid} is already confirmed, so I cannot cancel it here. "
              "Our representative will help you with the cancellation and contact you soon.")
_CANCEL: dict[str, str] = {
    HI: "Ji samajh gaya. Aapka order {oid} confirm ho chuka hai, isliye main ise yahan cancel nahi kar sakta. "
        "Hamare representative cancellation mein aapki madad karenge aur jaldi aapse sampark karenge.",
    EN: _CANCEL_EN,
}
_CANCEL[HINGLISH] = _CANCEL[HI]
_CANCEL_NATIVE: dict[str, str] = {   # not validated by a native speaker
    "mr": "ठीक आहे. तुमची ऑर्डर {oid} आधीच कन्फर्म झाली आहे, मी ती इथे रद्द करू शकत नाही. आमचे प्रतिनिधी रद्द करण्यात तुम्हाला मदत करतील आणि लवकरच संपर्क करतील.",
    "gu": "ઠીક છે. તમારો ઓર્ડર {oid} પહેલેથી કન્ફર્મ થઈ ગયો છે, હું તેને અહીં રદ કરી શકતો નથી. અમારા પ્રતિનિધિ રદ કરવામાં તમારી મદદ કરશે અને જલ્દી સંપર્ક કરશે.",
    "ta": "சரி. உங்கள் ஆர்டர் {oid} ஏற்கனவே உறுதிசெய்யப்பட்டுவிட்டது, இங்கே என்னால் அதை ரத்து செய்ய முடியாது. எங்கள் பிரதிநிதி ரத்து செய்ய உதவி, விரைவில் உங்களைத் தொடர்புகொள்வார்.",
    "te": "సరే. మీ ఆర్డర్ {oid} ఇప్పటికే నిర్ధారించబడింది, నేను దాన్ని ఇక్కడ రద్దు చేయలేను. మా ప్రతినిధి రద్దుకు సహాయం చేసి త్వరలో మిమ్మల్ని సంప్రదిస్తారు.",
    "kn": "ಸರಿ. ನಿಮ್ಮ ಆರ್ಡರ್ {oid} ಈಗಾಗಲೇ ದೃಢೀಕರಿಸಲಾಗಿದೆ, ನಾನು ಅದನ್ನು ಇಲ್ಲಿ ರದ್ದುಗೊಳಿಸಲು ಸಾಧ್ಯವಿಲ್ಲ. ನಮ್ಮ ಪ್ರತಿನಿಧಿ ರದ್ದತಿಗೆ ಸಹಾಯ ಮಾಡಿ ಶೀಘ್ರದಲ್ಲೇ ನಿಮ್ಮನ್ನು ಸಂಪರ್ಕಿಸುತ್ತಾರೆ.",
    "ml": "ശരി. നിങ്ങളുടെ ഓർഡർ {oid} ഇതിനകം സ്ഥിരീകരിച്ചിരിക്കുന്നു, എനിക്ക് ഇവിടെ അത് റദ്ദാക്കാൻ കഴിയില്ല. ഞങ്ങളുടെ പ്രതിനിധി റദ്ദാക്കാൻ സഹായിച്ച് ഉടൻ നിങ്ങളെ ബന്ധപ്പെടും.",
    "bn": "ঠিক আছে। আপনার অর্ডার {oid} ইতিমধ্যে নিশ্চিত হয়েছে, আমি এখানে তা বাতিল করতে পারি না। আমাদের প্রতিনিধি বাতিল করতে সাহায্য করবেন এবং শীঘ্রই যোগাযোগ করবেন।",
    "as": "ঠিক আছে। আপোনাৰ অৰ্ডাৰ {oid} ইতিমধ্যে নিশ্চিত হৈছে, মই ইয়াত বাতিল কৰিব নোৱাৰোঁ। আমাৰ প্ৰতিনিধিয়ে বাতিল কৰাত সহায় কৰিব আৰু সোনকালে যোগাযোগ কৰিব।",
    "or": "ଠିକ୍ ଅଛି। ଆପଣଙ୍କ ଅର୍ଡର {oid} ପୂର୍ବରୁ ନିଶ୍ଚିତ ହୋଇଯାଇଛି, ମୁଁ ଏଠାରେ ଏହାକୁ ବାତିଲ୍ କରିପାରିବି ନାହିଁ। ଆମ ପ୍ରତିନିଧି ବାତିଲ୍ କରିବାରେ ସାହାଯ୍ୟ କରିବେ ଏବଂ ଶୀଘ୍ର ଯୋଗାଯୋଗ କରିବେ।",
}
CANCEL_CONFIRMED_REPLY: dict[str, str] = _CANCEL | {c: f"{t} / {_CANCEL_EN}" for c, t in _CANCEL_NATIVE.items()}


def cancel_confirmed_reply(language: str, order_id: str) -> str:
    return CANCEL_CONFIRMED_REPLY.get(language, _CANCEL_EN).format(oid=order_id)
