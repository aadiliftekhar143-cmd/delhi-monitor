# दिल्ली मॉनिटर: Aman के लिए, यहीं से शुरू करें

रिपॉजिटरी: https://github.com/aadiliftekhar143-cmd/delhi-monitor

कोड पूरा है और टेस्ट पास हैं। आपका काम: सर्वर चालू करना और चाबियां (API keys) डालना। डोमेन नहीं खरीदना है।

| फाइल | क्या है |
|---|---|
| `docs/AMAN.md` | यही फाइल: सर्वर चालू करने के स्टेप |
| `docs/KEYS.md` | हर API key कहां से और कैसे मिलेगी |
| `docs/FLOW.md` | पूरा सिस्टम कैसे जुड़ा है, रोज़ का फ्लो, खर्चा |
| `README.md` | छोटे में सारे कमांड |
| `SOURCES.md` | X, Facebook, YouTube, Google, ई-पेपर कैसे पढ़े जाते हैं |

**नियम:** कोई key या पासवर्ड GitHub, WhatsApp या चैट में नहीं डालना। सिर्फ सर्वर की `.env` फाइल में। यह रिपॉजिटरी Public है।

---

## स्टेप 1: सर्वर लेना (10 मिनट)

1. DigitalOcean > Create > Droplet
2. Region: **Bangalore**, Image: **Ubuntu 24.04**, Size: **4 GB RAM / 2 CPU**
3. Login: SSH key (या पासवर्ड)। Backups चालू कर दें।
4. बनने के बाद उसका **IP** नोट करें, जैसे `139.59.12.34`

## स्टेप 2: सर्वर पर Docker और कोड (10 मिनट)

```bash
ssh root@139.59.12.34
curl -fsSL https://get.docker.com | sh
ufw allow 22 && ufw allow 80 && ufw allow 443 && ufw --force enable
git clone https://github.com/aadiliftekhar143-cmd/delhi-monitor /opt/delhi-monitor
cd /opt/delhi-monitor
cp .env.example .env
nano .env
```

`.env` में अभी सिर्फ ये भरें:

```
DOMAIN=139-59-12-34.sslip.io        # अपना IP, बिंदु की जगह डैश, आगे .sslip.io
DB_PASSWORD=कोई-लंबा-रैंडम-पासवर्ड
PANEL_PATH=कोई-गुप्त-शब्द           # पैनल का पता इसी से बनेगा
DEMO=1                              # पहले नमूना खबरों पर चलाएं
```

डोमेन खरीदना नहीं है। `.sslip.io` वाला पता फ्री है और HTTPS अपने आप लगता है।

## स्टेप 3: चालू करना (15 मिनट)

```bash
docker compose up -d --build
docker compose exec web python -m app.cli create-admin        # राहिल जी का नाम, नंबर, पासवर्ड (10+ अक्षर)
docker compose exec web python -m app.cli load-sources starter_sources.csv
docker compose ps                                             # चारों चलते दिखें: db, web, worker, caddy
```

जांच:
- `https://139-59-12-34.sslip.io/PANEL_PATH` खुले, लॉगिन हो
- "अभी स्कैन करें" दबाएं, 1-2 मिनट में नमूना रिपोर्ट दिखे
- पहली बार HTTPS बनने में 1-2 मिनट लग सकते हैं। न खुले तो `docker compose logs caddy` देखें।

**यहां तक होते ही पैनल का पता राहिल जी को भेजें।**

## स्टेप 4: असली चाबियां (`docs/KEYS.md` देखकर)

```bash
nano .env          # सारी keys भरें, DEMO=0 करें
mkdir -p secrets && nano secrets/firebase.json && chmod 644 secrets/firebase.json
docker compose up -d
```

पैनल के पहले पेज पर "API key" वाले हिस्से में हर चीज़ "डली है" दिखनी चाहिए। किसी सोर्स में दिक्कत हो तो उसकी लाल लाइन में कारण लिखा होगा।

## स्टेप 5: टीम (पैनल > टीम और शिफ्ट)
तीनों एम्प्लॉय जोड़ें (नाम, नंबर, 6 अंकों का PIN), अलर्ट का क्रम लगाएं। APK अभी नहीं बांटनी है, राहिल जी बताएंगे।

## रोज़ के काम

```bash
cd /opt/delhi-monitor
docker compose logs -f worker                       # स्कैन क्या कर रहा है
git pull && docker compose up -d --build            # नया कोड आने पर
docker compose exec -T db pg_dump -U monitor monitor | gzip > /root/backup-$(date +%F).sql.gz
```

बैकअप वाली लाइन cron में रोज़ रात लगा दें (`crontab -e`)।

## कुछ अटके तो
- `docker compose ps` में कोई बंद: `docker compose logs <नाम>` की आखिरी 30 लाइन भेजें
- पैनल में "स्कैन करने वाला हिस्सा बंद है": `docker compose up -d`
- गलती का स्क्रीनशॉट या लॉग राहिल जी को भेजें। उसमें कोई key न दिखे।
