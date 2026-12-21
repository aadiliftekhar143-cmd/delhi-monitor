# दिल्ली मॉनिटर

**सर्वर चालू करने के लिए पहले [`docs/AMAN.md`](docs/AMAN.md) पढ़ें।** Keys: [`docs/KEYS.md`](docs/KEYS.md)। पूरा फ्लो: [`docs/FLOW.md`](docs/FLOW.md)।

दिल्ली की राजनीतिक खबरें X, Facebook, YouTube, Google और ई-पेपर से हर 30 मिनट पर उठाता है, समरी बनाता है और 3 लोगों को बारी-बारी से अलर्ट देता है। जो पहले WhatsApp ग्रुप में भेज दे, बाकी को अलर्ट नहीं जाता।

| फोल्डर | क्या है |
|---|---|
| `server/` | स्कैनर, AI, अलर्ट, पैनल (Python, FastAPI, PostgreSQL) |
| `android/` | Android ऐप (Java, Firebase) |
| `.github/workflows/` | GitHub पर APK बनाना और सर्वर के टेस्ट |
| `SOURCES.md` | हर सोर्स कैसे काम करता है, key कहां से मिलेगी |

## 1. पहले बिना key के चलाकर देखें (15 मिनट)

```bash
cp .env.example .env     # DB_PASSWORD और PANEL_PATH भरें, DEMO=1 करें
docker compose up -d --build
docker compose exec web python -m app.cli create-admin
docker compose exec web python -m app.cli load-sources starter_sources.csv
```

सर्वर: Ubuntu, 4 GB RAM, Docker। डोमेन खरीदने की ज़रूरत नहीं: `.env` में `DOMAIN` = सर्वर का IP डैश के साथ + `.sslip.io` (जैसे `139-59-12-34.sslip.io`)। HTTPS अपने आप बन जाएगा। पोर्ट 80 और 443 खुले रखें।

पैनल: `https://DOMAIN/PANEL_PATH`। "अभी स्कैन करें" दबाएं, 1 मिनट में नमूना रिपोर्ट आ जाएगी। ऐप की स्क्रीन ब्राउज़र में `https://DOMAIN/app` पर भी खुलती है।

डेमो के बाद: `.env` में `DEMO=0` करें और `docker compose up -d`। टीम, सोर्स और सेटिंग बनी रहेंगी, नमूना रिपोर्ट पुरानी लिस्ट में दिखेंगी। सब कुछ मिटाकर नई शुरुआत करनी हो तभी `docker compose down -v` चलाएं।

## 2. असली key डालें

`SOURCES.md` देखकर `.env` भरें, फिर `docker compose up -d`। पैनल के पहले पेज पर दिखेगा कि कौन सी key डली है और किस सोर्स में दिक्कत है। हर API अकाउंट में भी महीने की खर्च लिमिट लगा दें।

## 3. Firebase (अलर्ट)

1. console.firebase.google.com पर प्रोजेक्ट बनाएं, Android ऐप जोड़ें: `com.coceptual.delhimonitor`।
2. `google-services.json` से चार चीज़ें `.env` में डालें: `project_id`, `mobilesdk_app_id` (APP_ID), `current_key` (API_KEY), `project_number` (SENDER_ID)। यह फाइल ऐप में डालने की ज़रूरत नहीं।
3. Project settings > Service accounts > Generate new private key। फाइल को सर्वर पर `secrets/firebase.json` रखें और `chmod 644 secrets/firebase.json` करें।
4. `docker compose up -d`

## 4. APK

कोड GitHub पर डालना: खाली प्राइवेट रिपॉजिटरी बनाएं, फिर `git clone -b main delhi-monitor.bundle delhi-monitor && cd delhi-monitor && git remote set-url origin <रिपॉजिटरी का पता> && git push -u origin main`

1. `sh android/make-keystore.sh` चलाएं। `monitor.jks` और पासवर्ड संभालकर रखें। ये खो गए तो ऐप अपडेट नहीं होगा, सबको हटाकर दोबारा इंस्टॉल करना पड़ेगा।
2. GitHub > Settings > Secrets and variables > Actions: Secrets में `KEYSTORE_B64` और `KEYSTORE_PASSWORD`, Variables में `SERVER_URL` (जैसे `https://monitor.example.com`)।
3. Actions > "APK बनाएं" > Run workflow। 5 मिनट बाद नीचे Artifacts में APK मिलेगा।
4. फाइल के नाम में `-v` के बाद वाला नंबर वर्शन नंबर है। पैनल > सेटिंग > Android ऐप में APK और यही नंबर डालें। टीम `https://DOMAIN/download/app.apk` से इंस्टॉल करेगी।

ऐप का डिज़ाइन `server/app/static/app.html` में है और फोन में सेव रहता है (`sw.js`), इसलिए तुरंत खुलता है। डिज़ाइन बदलने पर नया APK नहीं लगेगा: सर्वर पर बदलें, टीम को अगली बार ऐप खोलने पर दिख जाएगा। वाइब्रेशन, अलर्ट और WhatsApp शेयर Android की तरफ हैं, उनमें बदलाव पर नया APK लगेगा।

## 5. हर फोन पर

इंस्टॉल, लॉगिन, नोटिफिकेशन Allow, मेन्यू से बैटरी "No restrictions", फिर "टेस्ट अलर्ट"। Xiaomi, Vivo, Oppo और Realme में Autostart भी चालू करें।

## रोज़ का काम

- लॉग: `docker compose logs -f worker`
- बैकअप: `docker compose exec -T db pg_dump -U monitor monitor | gzip > backup.sql.gz` (cron में लगाएं), और DigitalOcean का weekly backup चालू रखें
- अपडेट: `git pull && docker compose up -d --build`
- टेस्ट: `cd server && pip install -r requirements.txt pytest && python -m pytest`
