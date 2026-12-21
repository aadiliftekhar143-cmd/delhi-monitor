# API keys: कहां से और कैसे

हर key सर्वर की `.env` में उसी नाम के आगे डालें, फिर `docker compose up -d`। हर अकाउंट में **महीने की खर्च लिमिट** ज़रूर लगाएं।

| `.env` में | कहां से | कैसे | अनुमानित खर्च/महीना |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | platform.claude.com | Billing में क्रेडिट डालें > API keys > Create key | ₹5,500 |
| `SERPER_API_KEY` | serper.dev | साइन अप > Dashboard में API key | ₹1,700 |
| `YOUTUBE_API_KEY` | console.cloud.google.com | नया प्रोजेक्ट > APIs & Services > "YouTube Data API v3" Enable > Credentials > API key | फ्री |
| `X_BEARER_TOKEN` | console.x.com | डेवलपर अकाउंट > App बनाएं > क्रेडिट डालें > Keys > Bearer Token | ₹4,200 |
| `APIFY_TOKEN` | apify.com | साइन अप > Settings > API & Integrations > Personal API token | ₹1,400 |
| `FACEBOOK_MODE` | | `apify` ही रहने दें | |

## Firebase (फोन पर अलर्ट, फ्री)

1. console.firebase.google.com > Add project
2. Android ऐप जोड़ें, package name: `com.coceptual.delhimonitor`
3. डाउनलोड हुई `google-services.json` से ये चार `.env` में:
   - `FIREBASE_PROJECT_ID` = `project_id`
   - `FIREBASE_APP_ID` = `mobilesdk_app_id`
   - `FIREBASE_API_KEY` = `current_key`
   - `FIREBASE_SENDER_ID` = `project_number`
4. Project settings > Service accounts > **Generate new private key**। यह फाइल सर्वर पर `secrets/firebase.json` नाम से रखें।
5. `.env` में `FCM_SERVICE_ACCOUNT=/run/secrets-files/firebase.json` पहले से लिखा है, उसे न बदलें।

## ई-पेपर
Key नहीं चाहिए। शुरू में टीम सुबह PDF पैनल > ई-पेपर में अपलोड करेगी। अपने आप पढ़ने का तरीका `SOURCES.md` में है।

## जांच
पैनल > आज का हाल > "API key": हर लाइन हरी ("डली है")। फिर "अभी स्कैन करें"। जिस सोर्स में दिक्कत हो, उसकी लाल लाइन में कारण दिखेगा, जैसे "क्रेडिट खत्म है" या "API key गलत है"।
