"""Made-up sample news for trying the system without any API key (DEMO=1). Nothing here is real."""
from .base import Raw, ok

SAMPLES = [
    ("x", "@namuna_handle", "", "नमूना: वार्ड की तीन गलियों में चार दिन से पानी नहीं आया, लोगों ने जल बोर्ड दफ्तर के बाहर प्रदर्शन किया।"),
    ("google", "नमूना न्यूज़", "नमूना: MCD की बैठक में सफाई बजट पर हंगामा, बैठक 20 मिनट रुकी",
     "विपक्ष ने कूड़ा उठाने के खर्च का हिसाब मांगा। मेयर ने अगली बैठक में रिपोर्ट देने को कहा।"),
    ("youtube", "नमूना चैनल", "नमूना: यमुना किनारे से ग्राउंड रिपोर्ट, नालों का पानी सीधे नदी में", "चैनल ने तीन जगहों से वीडियो दिखाया।"),
    ("facebook", "नमूना पेज", "", "नमूना: DTC बसों की कमी पर यात्रियों की शिकायत, शाम को स्टॉप पर लंबी कतार।"),
]


def fetch(db, sources, now, kind):
    ok(sources, now)
    stamp = f"{now:%Y%m%d%H%M%S}"
    return [Raw(k, f"demo-{stamp}", sources[0].id, a, t, x, "https://example.com/namuna", published=now)
            for k, a, t, x in SAMPLES if k == kind and sources]
