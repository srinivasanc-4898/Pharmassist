"""i18n.py - Tamil and Hindi for the screens counter staff use most:
sidebar menu, sign-in and billing. Everything else stays in English, and so
do invoices (GST invoices are normally issued in English).

The language is read once at sign-in (Settings -> Language).

NOTE: these translations were drafted for PharmAssist 2.1 and should be
checked by a native speaker before wide release. Untranslated text simply
falls back to English.
"""
LANGUAGES = {"en": "English", "ta": "தமிழ் (Tamil)", "hi": "हिन्दी (Hindi)"}

_T = {
    "ta": {
        # sidebar
        "SALES": "விற்பனை", "STOCK": "இருப்பு",
        "INSIGHTS": "அறிக்கைகள்", "ADMIN": "நிர்வாகம்",
        "Dashboard": "முகப்பு", "Billing": "பில்லிங்",
        "Returns": "திருப்பியவை",
        "Customers & credit": "வாடிக்கையாளர் & கடன்",
        "Refill reminders": "மருந்து நினைவூட்டல்",
        "Doctors": "மருத்துவர்கள்",
        "Purchases": "கொள்முதல்", "Stock Entry": "இருப்பு பதிவு",
        "Inventory": "சரக்கு பட்டியல்",
        "Suppliers": "விநியோகஸ்தர்கள்",
        "Reports": "அறிக்கைகள்", "Settings": "அமைப்புகள்",
        "Users": "பயனர்கள்", "Activity log": "செயல்பாடு பதிவு",
        "Backup & restore": "காப்புநகல் & மீட்பு",
        "Sign out": "வெளியேறு",
        # sign-in
        "Sign in": "உள்நுழை", "Username": "பயனர் பெயர்",
        "Password": "கடவுச்சொல்",
        "Forgot admin password?": "நிர்வாகி கடவுச்சொல் மறந்துவிட்டதா?",
        "That username and password don't match.": "பயனர் பெயரும் கடவுச்சொல்லும் பொருந்தவில்லை.",
        "Enter your username and password.": "பயனர் பெயர் மற்றும் கடவுச்சொல்லை உள்ளிடவும்.",
        # billing
        "New bill": "புதிய பில்", "Hold bill": "பில்லை நிறுத்து",
        "Held bills": "நிறுத்திய பில்கள்",
        "Find bill": "பில் தேடு", "Print last invoice": "கடைசி பில் அச்சிடு",
        "WhatsApp last bill": "கடைசி பில் WhatsApp",
        "Bill items": "பில் பொருட்கள்", "Clear bill": "பில்லை அழி",
        "Customer & prescription": "வாடிக்கையாளர் & மருந்துச் சீட்டு",
        "Mobile": "மொபைல்", "Customer name": "வாடிக்கையாளர் பெயர்",
        "Doctor": "மருத்துவர்", "Prescription no.": "மருந்துச் சீட்டு எண்",
        "Payment": "கட்டணம்", "Total": "மொத்தம்",
        "Taxable value": "வரிக்குட்பட்ட மதிப்பு",
        "Discount": "தள்ளுபடி", "Round off": "முழுமையாக்கல்",
        "Amount received": "பெற்ற தொகை",
        "Save bill && create invoice": "பில்லைச் சேமி",
        "Attach Rx photo": "மருந்துச் சீட்டு படம்",
        "Use loyalty points": "லாயல்டி புள்ளிகள் பயன்படுத்து",
        "Send bill on WhatsApp after saving": "சேமித்ததும் பில்லை WhatsApp-இல் அனுப்பு",
    },
    "hi": {
        "SALES": "बिक्री", "STOCK": "स्टॉक",
        "INSIGHTS": "रिपोर्ट", "ADMIN": "प्रशासन",
        "Dashboard": "डैशबोर्ड", "Billing": "बिलिंग",
        "Returns": "वापसी", "Customers & credit": "ग्राहक और उधार",
        "Refill reminders": "दवा रिमाइंडर", "Doctors": "डॉक्टर",
        "Purchases": "खरीद", "Stock Entry": "स्टॉक एंट्री",
        "Inventory": "इन्वेंटरी", "Suppliers": "सप्लायर",
        "Reports": "रिपोर्ट", "Settings": "सेटिंग्स",
        "Users": "यूज़र", "Activity log": "गतिविधि लॉग",
        "Backup & restore": "बैकअप और रीस्टोर",
        "Sign out": "साइन आउट",
        "Sign in": "साइन इन", "Username": "यूज़रनेम",
        "Password": "पासवर्ड",
        "Forgot admin password?": "एडमिन पासवर्ड भूल गए?",
        "That username and password don't match.": "यूज़रनेम और पासवर्ड मेल नहीं खाते।",
        "Enter your username and password.": "अपना यूज़रनेम और पासवर्ड डालें।",
        "New bill": "नया बिल", "Hold bill": "बिल रोकें",
        "Held bills": "रुके हुए बिल", "Find bill": "बिल खोजें",
        "Print last invoice": "आखिरी बिल प्रिंट करें",
        "WhatsApp last bill": "आखिरी बिल WhatsApp करें",
        "Bill items": "बिल की दवाएँ", "Clear bill": "बिल साफ़ करें",
        "Customer & prescription": "ग्राहक और पर्चा",
        "Mobile": "मोबाइल", "Customer name": "ग्राहक का नाम",
        "Doctor": "डॉक्टर", "Prescription no.": "पर्चा नंबर",
        "Payment": "भुगतान", "Total": "कुल",
        "Taxable value": "कर योग्य मूल्य", "Discount": "छूट",
        "Round off": "राउंड ऑफ़", "Amount received": "प्राप्त राशि",
        "Save bill && create invoice": "बिल सेव करें",
        "Attach Rx photo": "पर्चे की फ़ोटो",
        "Use loyalty points": "लॉयल्टी पॉइंट इस्तेमाल करें",
        "Send bill on WhatsApp after saving": "सेव के बाद बिल WhatsApp पर भेजें",
    },
}

_lang = "en"


def set_language(code):
    global _lang
    _lang = code if code in LANGUAGES else "en"


def language():
    return _lang


def tr(text):
    if _lang == "en":
        return text
    return _T.get(_lang, {}).get(text, text)


def load_from_settings(db):
    try:
        set_language(db.setting("language", "en") or "en")
    except Exception:
        set_language("en")
