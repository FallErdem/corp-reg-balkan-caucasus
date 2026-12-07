# corp-reg-balkan-caucasus

Yunanistan (GR), Sırbistan (RS), Bulgaristan (BG), Gürcistan (GE) ve Ermenistan (AM) resmi ticaret sicili kaynaklarından şirket kayıtlarını toplayan, artımlı (yalnız yeni/değişen kayıtlar) çalışan bir mekanizma.

> Bu README proje ilerledikçe genişletilecektir (kaynaklar, alan tablosu, doğrulama özeti, arayüz).

## Kurulum

Gereksinimler: Docker + Docker Compose. Yerelde (Docker dışında) çalıştırmak için ayrıca Python 3.12+.

```bash
cp .env.example .env     # .env içindeki POSTGRES_PASSWORD değerini değiştirin
docker compose up -d db  # PostgreSQL'i başlatır
```

### Seçenek A: Tamamen Docker içinde (Python kurulumu gerekmez)

```bash
docker compose build app
docker compose run --rm app init-db      # tabloları oluşturur
docker compose run --rm app countries    # ülke modüllerinin durumunu listeler
```

### Seçenek B: Bilgisayarınızda (geliştirme)

Ubuntu/Debian'da sanal ortam (venv) için önce şu paket gerekir (Python sürümünüze göre adı değişir):

```bash
sudo apt install python3.14-venv
```

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
corpreg init-db
corpreg countries
```

Komutları proje klasöründen çalıştırın: `.env` ve `config.yaml` bulunduğunuz klasörden okunur.

## Çalıştırma

```bash
corpreg run --country RS --mode incremental     # tek ülke, yalnız yeni/değişen
corpreg run --country ALL --mode incremental    # tüm ülkeler (biri hata verirse diğerleri devam eder)
corpreg run --country GE --mode full            # tam tarama (kesilirse kaldığı yerden devam eder)
corpreg refresh-ids --country BG --file ids.txt # listedeki kayıtları anında tazele
```

Docker ile aynı komutlar: `docker compose run --rm app run --country RS --mode incremental`

## Testler

```bash
docker compose up -d db
pytest
```

Testler `.env`'deki veritabanı adının sonuna `_test` eklenmiş ayrı bir veritabanı kullanır (ör. `corpreg_test`); yoksa otomatik oluşturulur. Asıl veritabanına dokunulmaz.
