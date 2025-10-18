# YouTube Shorts → Instagram Reels Otomasyonu (Adım Adım)

Bu paketle, belirlediğin YouTube kanalında **Shorts** çıktığında otomatik yakalayıp **Instagram Reels** olarak paylaşacağız.

> **Özet Akış:** YouTube API ile yeni kısa video → `yt-dlp` ile indir → S3'e yükle (geçici URL) → Instagram Graph API'ye Reels olarak gönder → Yayınla → Bir daha tekrar etme diye işaretle.

---

## 0) Önkoşullar

- **Linux (Ubuntu önerilir)**
- **Python 3.10+**
- **ffmpeg** (yt-dlp için gerekli): `sudo apt-get update && sudo apt-get install -y ffmpeg`
- **AWS S3** erişimi (bucket adı + erişim anahtarları)
- **Instagram Professional hesap** (Business/Creator) + Facebook Sayfası bağlı
- **YouTube Data API v3** anahtarı (API key)

---

## 1) Dosyaları indir

Bu arşivi indirin ve sunucunuza aktarın:

- `yit_autoposter.py`
- `.env.example`
- `requirements.txt`
- `yit-autoposter.service`
- Bu README

> Hepsi tek zip içinde de mevcut: **yit_bundle.zip**

---

## 2) Ortam değişkenlerini ayarla

`.env.example` dosyasını `.env` diye kopyalayın ve içini doldurun:

```bash
cp .env.example .env
nano .env
```

Gerekenler:
- `YT_API_KEY`, `YT_CHANNEL_ID`
- `IG_ACCESS_TOKEN`, `IG_USER_ID` (Instagram Graph için uzun ömürlü token)
- `S3_BUCKET` ve AWS kimlikleri

> IG erişim izinleri ve kurallar için Meta dokümanlarını takip edin. Video URL'si **herkese açık erişilebilir** olmalı (presigned URL ile sağlanır).

---

## 3) Kurulum

```bash
sudo mkdir -p /opt/yit
sudo cp yit_autoposter.py /opt/yit/
sudo cp .env /opt/yit/
sudo cp requirements.txt /opt/yit/
cd /opt/yit

python3 -m venv .venv
source .venv/bin/activate
pip install -U pip wheel
pip install -r requirements.txt
```

> `ffmpeg` yüklü değilse: `sudo apt-get install -y ffmpeg`

---

## 4) Test çalıştır

```bash
cd /opt/yit
source .venv/bin/activate
python yit_autoposter.py
```

- Konsolda "Starting YIT autoposter..." mesajını görürsünüz.
- YouTube kanalındaki son kısa videoları kontrol eder ve **yeni olan** varsa Instagram'a yollar.
- Çıkmak için `Ctrl + C`.

---

## 5) Servis olarak sürekli çalıştır (systemd)

Servis dosyasını yükleyin:

```bash
sudo cp yit-autoposter.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable yit-autoposter
sudo systemctl start yit-autoposter
sudo systemctl status yit-autoposter -l
```

Günlükleri izlemek için:
```bash
journalctl -u yit-autoposter -f
```

---

## 6) Nasıl çalışır?

- **Shorts tespiti:** YouTube aramasında `videoDuration=short` ve video süresi `<= 60s` filtrelenir.
- İndirilen video geçici olarak **S3**'e yüklenir, **presigned URL** üretilir (1 saat).
- **Instagram Graph API** ile **container** oluşturulup işlenmesi beklenir; sonra **publish** edilir.
- İşlenen video ID'leri `.yit_state.json`'a yazılır; aynı video tekrar yüklenmez.

---

## 7) Sık sorunlar

- **IG 400/401:** Token süresi bitmiş/izin eksik. Meta Developer konsolundan yenileyin.
- **Video işleme uzun sürüyor:** Script 15 sn aralıklarla ~10 dk bekler. Daha uzun gerekiyorsa döngüyü artırın.
- **S3 hatası:** AWS kimlikleri/bölge/bucket adını kontrol edin.
- **ffmpeg yok:** `apt-get install ffmpeg`.

---

## 8) Güvenlik / Uyumluluk

- Telif ve platform kurallarına uyun.
- Erişim anahtarlarını `.env` içinde tutun. Depolara **asla** commit etmeyin.
- Instagram Graph API sadece **Professional** hesaplarda yayınlamayı destekler.

---

## 9) Windows/Mac notu

- Arkaplanda servis için Linux (systemd) en stabil yoldur.
- Mac için `launchd`, Windows için `nssm` veya Task Scheduler ile benzer şekilde kalıcı hale getirilebilir.

İyi otomasyonlar! 🎬
