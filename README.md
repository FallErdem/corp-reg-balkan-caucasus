# corp-reg-balkan-caucasus

Sırbistan (RS), Gürcistan (GE), Bulgaristan (BG) ve Ermenistan (AM) resmi ticaret sicili kaynaklarından şirket
kayıtlarını toplayan ve tekrar çalıştırıldığında yalnız yeni/değişen kayıtları yazan (artımlı) bir mekanizma
(Yunanistan modülü bu sürümde yok). Veriler PostgreSQL'de tutulur; komut satırı (`corpreg`) ve tarayıcıdan kullanılan
basit bir arayüz vardır.

| Ülke | Kaynak | Durum |
|---|---|---|
| Sırbistan (RS) | APR açık verisi (resmi API) | hazır |
| Gürcistan (GE) | Geostat iş kaydı (resmi açık API) | hazır |
| Bulgaristan (BG) | Ticaret Sicili günlük XML dosyaları (data.egov.bg) | hazır (2021'den bu yana) |
| Ermenistan (AM) | Devlet Sicili portalı (e-register.moj.am) | hazır (ilk tam tarama sürüyor) |
| Yunanistan (GR) | GEMI Open Data API | bu sürümde yok |

Kayıt sayıları ve veri kalitesi: [`samples/validation_summary.md`](samples/validation_summary.md).

---

## İçindekiler

1. [Nasıl çalışır](#nasıl-çalışır)
2. [Kurulum](#kurulum) · [Hazır veriyle kurulum](#hazır-veriyle-kurulum)
3. [Çalıştırma](#çalıştırma)
4. [Düzenli çalıştırma](#düzenli-çalıştırma)
5. [Yapılandırma, hız limiti ve hata yönetimi](#yapılandırma-hız-limiti-ve-hata-yönetimi)
6. [Kaynaklar](#kaynaklar)
7. [Alanlar](#alanlar)
8. [Transliterasyon](#transliterasyon)
9. [Veritabanı](#veritabanı)
10. [Örnek çıktılar ve doğrulama](#örnek-çıktılar-ve-doğrulama)
11. [Web arayüzü](#web-arayüzü)
12. [Testler](#testler)
13. [Proje yapısı](#proje-yapısı)

---

## Nasıl çalışır

Her ülkenin kendi modülü vardır (`src/corpreg/countries/`). Modül kaynağını okur ve her şirketi ortak bir kayıt
biçimine (`records.py`) çevirir. Veritabanına yazma, değişiklik tespiti ve geçmiş tutma bütün ülkeler için aynı
koddan (`runner.py`, `upsert.py`) geçer.

- **Tekil kimlik (`record_id`):** `<ülke>:<kayıt numarası>`, ör. `RS:21533584`.
- **İçerik özeti (`content_hash`):** Kaydın bütün içeriğinin (alanlar, kişiler, ilanlar, kaynağın ham kaydı)
  SHA-256 özeti. Liste sıraları özetten önce sıralanır, sorgu zamanı gibi her istekte değişen alanlar özete
  girmez.
- **Yalnız değişenler yazılır:** Kayıt yoksa eklenir; özeti aynıysa yalnız `last_seen_at` güncellenir;
  özeti farklıysa eski hali `company_history` tablosuna kopyalanır (`changed_fields`, `valid_from`/`valid_to`
  ile), satır yeni değerlerle güncellenir.
- **Kaynakta artık görünmeyenler:** Tam taramada görülmeyen kayıtlar silinmez, `missing_since` ile işaretlenir.
  Tarama önceki kayıt sayısının yarısından azını görürse (kaynak yarım dönmüş olabilir) işaretleme yapılmaz.
- **Kaldığı yerden devam:** Uzun taramalar ilerlemeyi `checkpoints` tablosuna (ve gerekiyorsa `data/<ülke>/`
  altındaki dosyalara) düzenli kaydeder. Kesilen tarama bir sonraki çalıştırmada kaldığı yerden sürer.
  Checkpoint, ona kadar üretilen kayıtlarla aynı veritabanı işleminde (transaction) yazılır.
- **Ülkeler birbirinden bağımsızdır:** `--country ALL` ile çalışırken bir ülke hata verirse yalnız onun
  çalıştırması "failed" olur, diğerleri devam eder. Aynı ülke aynı anda iki kez çalışamaz (kilit).
- **Bozuk kaynak koruması:** Okunamayan (atlanan) kayıtların oranı %5'i geçerse çalıştırma "failed" sayılır;
  kaynağın biçimi değişmiş olabilir.
- Her çalıştırma `runs` tablosuna istatistikleriyle yazılır.

## Kurulum

Gereksinimler: Docker + Docker Compose. Yerelde (Docker dışında) çalıştırmak için ayrıca Python 3.12+.

```bash
cp .env.example .env     # .env içindeki POSTGRES_PASSWORD değerini değiştirin
docker compose up -d db  # PostgreSQL'i başlatır
```

### Seçenek A: Tamamen Docker içinde (Python kurulumu gerekmez)

```bash
docker compose build app
docker compose run --rm app init-db      # tabloları oluşturur / günceller
docker compose run --rm app countries    # ülke modüllerinin durumunu listeler
docker compose up -d ui                  # arayüz: http://localhost:8000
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

**Güncellemeden sonra:** Kodu güncellediğinizde arayüzü açmadan önce `corpreg init-db` çalıştırın (veritabanı
şeması değişmiş olabilir; ör. işaretsiz arama için gereken `unaccent` eklentisi ve index'ler).

### Hazır veriyle kurulum

Bütün kaynakları baştan çekmek uzun sürer (Ermenistan taraması günler, Bulgaristan için Bulgaristan proxy'si ve
saatler). Toplanmış veri, GitHub'daki **Releases** bölümünde ek dosyalar olarak verilir (git'e girmez, boyutu
büyük):

| Dosya | İçerik |
|---|---|
| `corpreg_db.dump` | Veritabanının tamamı (`pg_dump`): şirketler, kişiler, ilanlar, finansallar, geçmiş, checkpoint'ler, çalıştırmalar |
| `am_discovery.sqlite.gz` | Ermenistan taramasının bulma dosyası (taramaya kaldığı yerden devam için) |
| `bg_state.sqlite.gz`, `bg_resources.json`, `bg_manifest.jsonl` | Bulgaristan'ın işlenmiş durumu, dosya listesi ve indirme kaydı (yalnız yeni günlük dosyaları almak için) |
| `SHA256SUMS` | Dosyaların özetleri |

2 GB'tan büyük dosyalar `.part00`, `.part01`... diye parçalanmıştır.

1. Release'deki dosyaları proje klasöründe `release/` klasörüne indirin ve kontrol edin; parça varsa birleştirin:

   ```bash
   cd release
   sha256sum -c SHA256SUMS
   for f in $(ls *.part00 2>/dev/null); do cat "${f%.part00}".part* > "${f%.part00}"; done
   cd ..
   ```

2. Veritabanını başlatıp dökümü yükleyin (veri büyük olduğu için birkaç dakika - yarım saat sürebilir), sonra şemayı
   kontrol edin:

   ```bash
   docker compose up -d db
   docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --no-privileges' < release/corpreg_db.dump
   corpreg init-db          # Docker ile: docker compose run --rm app init-db
   ```

3. Kaldığı yerden devam için tarama dosyalarını yerine koyun:

   ```bash
   mkdir -p data/am data/bg/daily
   gunzip -c release/am_discovery.sqlite.gz > data/am/discovery.sqlite
   gunzip -c release/bg_state.sqlite.gz > data/bg/state.sqlite
   cp release/bg_resources.json data/bg/resources.json
   cp release/bg_manifest.jsonl data/bg/daily/manifest.jsonl
   ```

4. Artık arayüz (`corpreg ui`) bütün veriyi gösterir. Güncellemeye devam etmek için:
   - `corpreg run -c AM`: Ermenistan taraması paketin hazırlandığı yerden sürer. Bulma dosyası ile veritabanındaki
     checkpoint birbirine aittir; dosya eksikse ya da başka bir paketten gelirse tarama baştan başlar.
   - `corpreg run -c BG`: yalnız paketten sonra yayımlanan günlük dosyalar indirilir (Bulgaristan proxy'si gerekir,
     bkz. [Bulgaristan](#bulgaristan-bg)).
   - `corpreg run -c RS`, `corpreg run -c GE`: her zamanki gibi.

Paketi hazırlamak (veriyi toplayan taraf için): çalışan bütün `corpreg run` işlemlerini durdurup
`bash scripts/make_data_release.sh` çalıştırın; dosyalar `release/` altına yazılır, GitHub'da yeni bir Release
oluşturup ek dosya olarak yükleyin.

## Çalıştırma

```bash
corpreg run --country RS --mode incremental     # tek ülke, yalnız yeni/değişen (varsayılan mod)
corpreg run --country ALL --mode incremental    # tüm ülkeler, sırayla (biri hata verirse diğerleri devam eder)
corpreg run --country GE --mode full            # tam tarama (kesilirse kaldığı yerden devam eder)

corpreg refresh-ids --country GE --file ids.txt # dosyadaki kayıt numaralarını kaynaktan anında tazeler
corpreg run --country GE --refresh-ids ids.txt  # aynısı

corpreg status                                  # ülke başına kayıt sayıları, son çalıştırmalar, süren taramalar
corpreg validate                                # veri kalite kontrolü -> samples/validation_summary.md
corpreg export                                  # her ülkeden 100 kayıtlık örnek -> samples/
corpreg export --country BG --limit 0 --gzip    # bir ülkenin tamamı, sıkıştırılmış JSONL + CSV
corpreg ui                                      # web arayüzü: http://localhost:8000
```

`ids.txt`: her satırda bir kayıt numarası. Docker ile aynı komutlar: `docker compose run --rm app run --country RS`.

**Modlar:**
- `incremental`: yalnız yeni/değişmiş olabilecek kayıtlar. Kaynakta "şu tarihten sonra değişenler" filtresi
  yoksa dosyanın tamamı okunur ve değişmeyenler `content_hash` ile ayıklanır (yazılmaz). Ülkeye göre ayrıntı:
  [Kaynaklar](#kaynaklar).
- `full`: kaynağın tamamı; sonunda kaynakta artık görünmeyen kayıtlar işaretlenir.
- `refresh` (`--refresh-ids`): yalnız verilen kayıt numaraları.

## Düzenli çalıştırma

Program kendi zamanlayıcısını içermez; tek komutla (`corpreg run -c XX`) yeni/değişen veriyi çeker. İstenen
sıklık için `cron` örneği (`crontab -e`, yolları kendinize göre değiştirin):

```cron
# Sırbistan: haftalık (APR dosyası ayda bir değişir; değişmediyse indirilmez)
0 3 * * 1   cd /yol/corp-reg-balkan-caucasus && .venv/bin/corpreg run -c RS >> logs/cron.log 2>&1
# Bulgaristan: her gün (sicil her gün yeni bir günlük dosya yayımlar)
30 6 * * *  cd /yol/corp-reg-balkan-caucasus && .venv/bin/corpreg run -c BG >> logs/cron.log 2>&1
# Gürcistan: aylık
0 4 1 * *   cd /yol/corp-reg-balkan-caucasus && .venv/bin/corpreg run -c GE >> logs/cron.log 2>&1
# Ermenistan: aylık (tarama günler sürer; önceki çalıştırma sürüyorsa yenisi "skipped" olur)
0 2 15 * *  cd /yol/corp-reg-balkan-caucasus && .venv/bin/corpreg run -c AM >> logs/cron.log 2>&1
```

Docker ile: `docker compose run --rm app run -c RS`.

## Yapılandırma, hız limiti ve hata yönetimi

Kod içine gömülü ayar yoktur:

- **`.env`** (repoya girmez; şablonu `.env.example`): veritabanı bilgileri, API anahtarları, proxy adresleri
  (`HTTP_PROXY_URL` tüm istekler için, `PROXY_URL_<ÜLKE>` yalnız bir ülke için).
- **`config.yaml`**: kaynak başına dakikadaki istek sayısı (`requests_per_minute`), zaman aşımı, yeniden deneme
  sayısı ve bekleme süreleri, proxy, ek sertifikalar ve ülkeye özel seçenekler (`options`). Varsayılanlar
  `defaults` altında, ülkeye özel değerler `countries.<ÜLKE>` altındadır.

**Hata yönetimi** (`http.py`):
- Her istek kaynağın dakikalık sınırına göre sıraya girer (istekler arasında en az `60 / requests_per_minute`
  saniye).
- 429 ve 5xx cevaplarında, bağlantı hatalarında üstel bekleme (exponential backoff) ile yeniden denenir.
- Sunucu `Retry-After` gönderirse o kadar beklenir; `X-RateLimit-Remaining: 0` gelirse `X-RateLimit-Reset`
  süresi dolana kadar sonraki istek bekletilir.
- TLS sertifikası her zaman doğrulanır. Ara sertifikasını göndermeyen sunucu için (Sırbistan APR) eksik ara
  sertifika `certs/` altında verilir.

**Eşzamanlılık:** Bir ülkenin istekleri bilerek sıralı gider; her kaynağın hızı `requests_per_minute` ile
ayarlanır. Paralel istek hızlandırmaz: Ermenistan portalı aynı anda iki istek gelince 429 döndürüyor; Gürcistan
ve Sırbistan tek dosya veriyor; Bulgaristan'da sınır kaynağın tarafında. Farklı ülkeler ise birbirinden
bağımsız olduğu için ayrı süreçler olarak aynı anda çalıştırılabilir (`corpreg run -c GE` ve `corpreg run -c AM`
iki ayrı terminalde); her ülkenin kendi kilidi vardır.

## Kaynaklar

Kaynaklar şartnamedeki önerilerden başlanarak araştırıldı; daha eksiksiz ya da resmi olarak toplu indirmeye
izin veren kaynak bulunduğunda o kullanıldı (Gürcistan'da NAPR yerine Geostat gibi). Kullanım şartı script ile
veri indirmeyi yasaklayan ya da bot koruması olan sayfalar kullanılmadı.

### Sırbistan (RS)

| Veri | Kaynak | Lisans | Güncelleme |
|---|---|---|---|
| Şirketler | APR Open Data: `https://openapi.apr.gov.rs/api/opendata/companies` | SODL (kaynak gösterilerek serbest) | Aylık |
| Finansallar | APR Open Data: `https://openapi.apr.gov.rs/api/opendata/companies/financial-statements` | SODL | Aylık |
| Faaliyet kodu adları | Sırbistan İstatistik Kurumu, KD2010–KD2025 eşleme tablosu: `https://www.stat.gov.rs/media/421935/tabela-veza-kd2010-i-kd2025.xlsx` | Resmi yayın | Çalışma anında indirilir, `data/reference/` altında 30 gün saklanır |

- **Artımlı:** Önce şirket dosyasının yalnız ilk birkaç KB'ı okunur. İçindeki tarih (`DatumPreseka`) son
  başarılı çalıştırmadakiyle aynıysa dosya değişmemiştir, tamamı indirilmez.
- **Kapsam:** Aktif, tasfiyede ve iflasta olan şirketler. Açık veride vergi numarası (PIB), sokak adresi (yalnız
  belediye var), yöneticiler, ilanlar ve silinmiş şirketler yoktur. APR'nin arama portalı bu bilgileri gösteriyor
  ama script ile veri indirmeyi açıkça yasaklıyor; kullanılmaz.
- Finansal tutarlar **bin dinar** cinsindendir (`unit_multiplier = 1000`). Kaynak yalnız son yılı verir; yıllar
  veritabanında birikir.
- Sırbistan 1 Ocak 2027'de KD 2010'dan KD 2025 faaliyet sınıflandırmasına geçiyor; APR kodları kendiliğinden
  çeviriyor. Kodun hangi sınıflandırmaya ait olduğu veriden belirlenir ve `activity_scheme` sütununda saklanır.
- APR sunucusu TLS ara sertifikasını göndermiyor: Sectigo'nun resmi ara sertifikası
  `certs/sectigo_ssl2buy_emea_rsa_dv_ca.pem` olarak eklendi (`config.yaml` → `extra_ca_files`).

### Gürcistan (GE)

| Veri | Kaynak | Lisans | Güncelleme |
|---|---|---|---|
| İş kaydı (şirketler, bireysel girişimciler, dernekler, kamu kurumları) | Geostat (Gürcistan Ulusal İstatistik Ofisi), `https://br.geostat.ge` sitesinin açık API'si: `https://br-api.geostat.ge/api/documents/export` | İzin almadan ticari/ticari olmayan kullanım serbest, Geostat kaynak gösterilmeli ([şartlar](https://www.geostat.ge/en/page/monacemta-gamoyenebis-pirobebi)) | Sürekli |

- **Neden NAPR değil:** NAPR'ın (enreg.reestri.gov.ge) toplu indirmesi yok, yalnız tek tek sorgu var. Geostat
  aynı kaydı (~1,16 milyon birim) tek bir CSV dışa aktarımıyla veriyor.
- **Artımlı:** Kaynakta "şu tarihten sonra değişenler" filtresi yok; dosyanın tamamı indirilir (~1 GB, birkaç
  dakika), değişmeyen kayıtlar `content_hash` ile ayıklanır. Sayfalı JSON yerine tek CSV kullanılır: sayfalar
  sabit sıralamasız geldiği için uzun taramada kayıt kayabiliyor; CSV tek sorgunun tutarlı görüntüsü.
- **Kaldığı yerden devam:** İndirilen dosya `data/ge/` altında tutulur, işlenen satır sayısı checkpoint'e yazılır.
- **Vergi numarası** kaynakta ayrı sütun değil; Gürcistan Vergi Kanunu md. 66'ya göre türetilir: sicile kayıtlı
  birimlerde 9 haneli kimlik kodu, Gürcü vatandaşı bireysel girişimcilerde 11 haneli kişisel numara.
- **Yöneticiler ve ortaklar:** "Head" ve "Partner" alanlarından; ortaklarda varsa hisse oranı. Kaynak eski ve yeni
  ortakları tarihsiz aynı listede verebildiği için bazı şirketlerde hisse toplamı %100'ü aşıyor (kaynağın verisi,
  düzeltilmez).
- **Kaynaktaki kodlama bozuklukları** (bazı tırnaklar ve ev numarası işareti) değiştirilmeden saklanır; doğrulama
  özetinde listelenir.

### Bulgaristan (BG)

| Veri | Kaynak | Lisans | Güncelleme |
|---|---|---|---|
| Ticaret Sicili ve Kâr Amacı Gütmeyen Tüzel Kişiler Sicili günlük değişiklik dosyaları (XML) | Bulgaristan Ulusal Açık Veri Portalı, Sicil Ajansı (Агенция по вписванията) veri seti: `https://data.egov.bg` (veri seti `2df0c2af-e769-4397-be33-fcbe269806f3`) | Açık veri | Her gün bir dosya |

- **Yöntem:** Her günlük dosya o gün sicile yazılan değişiklikleri içerir. Dosyalar tarih sırasıyla işlenerek her
  şirketin güncel hali kurulur ve `data/bg/state.sqlite` dosyasında tutulur. Bir dosyada değişen şirketler
  veritabanına yeniden yazılır.
- **Artımlı:** Yalnız henüz işlenmemiş günlük dosyalar indirilip işlenir. Bir dosya henüz inmemişse ondan
  sonrakiler bekletilir (sıra bozulursa eski bir değişiklik yeninin üstüne yazılabilir).
- **Kapsam:** Sunucuda yalnız 2021'den bu yanaki günlük dosyalar var. 2008–2020 için veri setinde 52 çeyreklik arşiv
  ZIP'i listeleniyor ama sunucuda yok: farklı yıllardan kontrol edilen 10 dosyanın (2008, 2009, 2011, 2015, 2017,
  2020; 09–10.12.2026) hepsinin sayfasında "Няма информация за показване" (gösterilecek bilgi yok) yazıyor, indirme
  bağlantısı yok (kontrol scripti: `logs/` altında, repoda değil). Bu yüzden yalnız **01.01.2021'den sonra sicilde en az bir işlemi olan** şirketler bulunur.
  Bir şirketin 2021'den önce yazılıp sonra değişmemiş alanları (ör. adres) eksik olabilir; kuruluş tarihi yalnız
  2021'den sonra kurulanlarda bilinir.
- **Sunucuda olmayan 7 günlük dosya:** 04.06.2021, 10.08.2022, 19.04.2023, 09.12.2024, 18.12.2024, 21.10.2025,
  19.05.2026. Bu günlerin değişiklikleri eksiktir (aynı şirketin sonraki işlemleri gelince düzelir).
- **Erişim:** data.egov.bg yalnız Bulgaristan IP'lerine cevap veriyor (dışarıdan 403). Bulgaristan çıkışlı bir
  proxy gerekir: `.env`'de `PROXY_URL_BG` ya da proje klasöründe `bg_proxies.txt` (her satırda bir proxy:
  `http://ip:port` ya da `socks5://ip:port`; repoya girmez). Biçim ve kullanılmış ücretsiz proxy'ler:
  [`bg_proxies.example.txt`](bg_proxies.example.txt) (`cp bg_proxies.example.txt bg_proxies.txt`). Listedeki proxy'ler sırayla denenir, son çalışan
  önce kullanılır. Docker'da proje klasörü konteynere bağlı olmadığı için dosyayı `data/` altına koyup
  `config.yaml`'da `proxies_file: data/bg_proxies.txt` yazın (ya da `.env`'de `PROXY_URL_BG` kullanın).
- **Sicil portalı (EPZEU) kullanılmıyor:** Eksik alanları şirket şirket portaldan tamamlayan kod var
  (`countries/bg_portal.py`, dakikada en çok 5 istek) ama **kapalı** (`portal_fill: false`). Portal, tarayıcı
  dışından gelen doğrudan API isteklerinin bağlantısını kesiyor (09.12.2026); bot korumasını aşmamak için
  kullanılmıyor.
- **Vergi numarası:** EIK aynı zamanda vergi kimlik numarasıdır (KDV numarası `BG` + EIK).
- **Yöneticiler:** Müdürler, ortaklar (sermayeye göre hisse oranıyla), tek ortak, yönetim/denetim kurulları,
  tasfiye memurları, iflas idarecileri, prokuristler, gerçek faydalanıcılar. Kişilerin kişisel numarası (EGN)
  dosyalarda açık değil, özet (hash) halinde; aynı kişi farklı şirketlerde aynı özetle tanınır.
- **İlanlar (`announcements`):** Sicilde yayımlanan belgeler (yıllık mali tablolar, ortaklık sözleşmesi vb.).
- **Ayarlar** (`config.yaml` → `countries.BG.options`): `download` (false: yalnız elde olan dosyalar işlenir),
  `rebuild_state` (true: durum baştan kurulur; dönüşüm kuralları değişirse bir kez), `proxies_file`,
  `portal_fill`.

### Ermenistan (AM)

| Veri | Kaynak | Lisans | Güncelleme |
|---|---|---|---|
| Tüzel kişiler (ücretsiz bilgiler: kayıt no, kayıt tarihi, vergi no, adres, durum, tür) | Adalet Bakanlığı Tüzel Kişiler Devlet Sicili Ajansı portalı: `https://e-register.moj.am` | Kamuya açık sorgu | Sürekli |
| Arama planı için ad listesi | Devlet Gelir Komitesi (SRC) mükellef listeleri: `https://www.src.am` ("Information on taxpayers", Excel; [opendataam/arm-tax-major](https://github.com/opendataam/arm-tax-major) arşivinden, 03.12.2026) | Resmi yayın | – |

- **Neden bu yöntem:** Portalda resmi API, toplu indirme ya da "tüm kayıtları listele" yok. Yalnız ada göre arama
  var ve bir arama en fazla 200 sonuç veriyor. Kayıtlar aşamalı aramayla bulunur:
  1. **plan:** SRC listelerindeki adlardan seçilmiş, 200 sınırının altında kalan arama kelimeleri
     (`reference/am_seed.py`, `reference/am_seed.json.gz`);
  2. **kontrol:** kapsamı tarafsız ölçmek için sabit tohumlu 300 rastgele Ermeni harf üçlüsü;
  3. **kartopu:** bulunan adlarda geçen, henüz aranmamış harf üçlüleri; 200 sınırına takılan aramalar bulunan
     adlara göre bir harf uzatılır. Yeni arama kalmayınca biter;
  4. **ayrıntılar:** bulunan her kaydın sayfası çekilir;
  5. **vergi numarası:** SRC'de olup aramalarla bulunamayan kayıtlar vergi numarasıyla (kesin eşleşme) aranır.
- **Hız:** Portal aynı anda iki istek gelince 429 veriyor; istekler sıralı, dakikada en çok 90.
- **Kaldığı yerden devam:** Bulunan kayıtlar ve tamamlanan aramalar `data/am/discovery.sqlite` dosyasında,
  aşama ve konum checkpoint'te tutulur.
- **Artımlı:** Portalda "son kayıtlar" listesi olmadığından şimdilik tam taramayla aynıdır (yarım kalan taramaya
  devam eder ya da yenisini başlatır). Tam tarama günler sürer.
- **Bireysel girişimciler** (`Ա/Ձ`) varsayılan olarak alınmaz (`include_individuals: false`): aramalarda bulunur
  ama sayfaları çekilmez.
- **Kapsam dışı:** Yöneticiler ve ortaklar portalda ücretli bilgidir, alınmaz. Faaliyet kodu portalda yok.

### Yunanistan (GR)

Bu sürümde Yunanistan modülü yok. Planlanan kaynak GEMI Open Data API'dir
(`https://opendata-api.businessportal.gr`, ücretsiz API anahtarı: `https://opendata.businessportal.gr/register/`,
dakikada 8 istek). Anahtar için `.env.example`'da `GEMI_API_KEY`, hız için `config.yaml`'da GR ayarı hazırdır.
Arayüzde Yunanistan "veri yok" olarak görünür.

## Alanlar

Bütün ülkeler ortak `companies` tablosuna yazılır. "–": kaynakta yok.

| Alan | Sırbistan (RS) | Gürcistan (GE) | Bulgaristan (BG) | Ermenistan (AM) |
|---|---|---|---|---|
| `registration_number` | Matični broj (8 hane) | Kimlik kodu (9 hane; bireysel 10–11) | EIK (9 ya da 13 hane) | Devlet kayıt numarası |
| `tax_id` | – | türetilir (Vergi Kanunu md. 66) | EIK | ՀՎՀՀ (8 hane) |
| `legal_name` | ✓ (Kiril / Latin) | ✓ (Gürcüce) | ✓ (Bulgarca) | ✓ (Ermenice) |
| `legal_name_latin` | ✓ | ✓ | ✓ | ✓ |
| `legal_form` | ✓ | ✓ | ✓ (Bulgarca adı) | tür eki (ör. ՍՊԸ) |
| `status` | ✓ | ✓ | ✓ | ✓ |
| `incorporation_date` | ✓ | ✓ | 2021'den sonra kurulanlarda | ✓ |
| `activity_code` / `activity_description` | ✓ (KD2010 / KD2025) | ✓ (NACE Rev. 2, kayıtların ~yarısında) | ✓ (NKID) | – |
| `address_full` | – (yalnız belediye) | ✓ | ✓ | ✓ |
| `city` | ✓ (belediye) | ✓ | ✓ | ✓ |
| `officers` | – | ✓ (yönetici, ortak) | ✓ (bkz. Bulgaristan) | – (ücretli) |
| `announcements` | – | – | ✓ (yayımlanan belgeler) | – |
| `financials` | ✓ (son yıl, bin dinar) | – | – | – |

- **`status`** ortak değerlere çevrilir: `active`, `inactive`, `liquidation`, `bankruptcy`, `dissolved`,
  `unknown`. Kaynaktaki asıl değer `status_detail`'de kalır.
- **Her kayıtta:** `source_name`, `source_url`, `country`, `first_seen_at`, `last_seen_at`,
  `last_changed_at`, `missing_since` ve kaynağın ham kaydı (`raw`, JSON).
- **Bilinmeyen değerler** `NULL` saklanır (arayüzde "Bilinmiyor"); kaynağın orijinal değeri `raw` içinde kalır.

## Transliterasyon

Bütün metinler UTF-8 saklanır; şirket ve kişi adları ayrıca Latin harflere çevrilir (`translit.py`).

| Dil | Sistem |
|---|---|
| Sırpça | Resmi Latin alfabesi (Gaj), `cyrtranslit` kütüphanesi; tamamı büyük harfli kelimelerde çift harfler de büyük (`ЏЕЈ` → `DŽEJ`) |
| Gürcüce | Ulusal transliterasyon sistemi (2002), kesme işaretsiz |
| Ermenice | BGN/PCGN (1981), kesme işaretsiz; 52 gerçek adla yapılan karşılaştırmada bilinen Latin yazılışların 49'unu verdi (ISO 9985: 23) |
| Bulgarca | 2009 Transliterasyon Yasası (BM'nin de önerdiği "Streamlined System"); kelime sonu `ия` → `ia`, `България` → `Bulgaria` |
| Yunanca | ELOT 743 temel eşlemesi (adlara karışmış Yunan harfleri için) |

Adlara karışmış başka alfabe harfleri de çevrilir: Latin harfli bir kelimenin içindeki Kiril harf görünüşü aynı
Latin harfe çevrilir (kaynakta `СOMPANY`, Kiril `С` ile → `COMPANY`).

Arayüzdeki ad aramasında büyük/küçük harf ve işaret farkı gözetilmez: `cacak` yazınca `Čačak` da bulunur
(PostgreSQL `unaccent`).

## Veritabanı

| Tablo | İçerik |
|---|---|
| `companies` | Şirketlerin güncel hali (yukarıdaki alanlar) |
| `company_history` | Değişen kayıtların önceki halleri: tam kayıt (`snapshot`), değişen alanlar, geçerlilik aralığı |
| `officers` | Yöneticiler, ortaklar, temsilciler (rol, hisse oranı, tüzel kişi mi) |
| `announcements` | İlanlar / yayımlanan belgeler |
| `financials` | Yıllık finansal göstergeler (yıl bazında birikir) |
| `checkpoints` | Uzun taramaların kaldığı yer |
| `runs` | Çalıştırmalar: mod, durum, süre, istatistikler |

Şema Alembic migration'larıyla kurulur ve güncellenir (`corpreg init-db`, `src/corpreg/migrations/`).

## Örnek çıktılar ve doğrulama

`samples/` klasöründe her ülkeden 100 kayıtlık örnek ve doğrulama özeti vardır:

- `<ÜLKE>_sample.jsonl`: bir satır bir şirket; yöneticiler, ilanlar, finansallar, değişiklik geçmişi ve ham kayıt
  iç içe.
- `<ÜLKE>_sample.csv`: yalnız şirket alanları (Excel'de açılsın diye UTF-8 BOM'lu).
- `validation_summary.md`: `corpreg validate` çıktısı.

Örnekler "ilk 100" değil: kayıtlar, kayıt numarasının özetine göre sıralanıp seçilir. Böylece her seferinde aynı
kayıtlar gelir ama eski/yeni, aktif/pasif karışık olur. Değişiklik geçmişi görünsün diye ~%10'u geçmişi olan
kayıtlardan seçilir.

`corpreg validate` ülke başına şunlara bakar:
- **Hacim:** kayıt sayısı, durum dağılımı, kaynakta artık görünmeyenler, son çalıştırmalar.
- **Boş/bozuk alanlar:** alan doluluğu (kaynağın hiç vermediği alanlar ayrı gösterilir), kayıt ve vergi
  numarasının ülkeye özgü biçimi.
- **UTF-8 / alfabe bozulması:** yanlış kodlama izleri, görünmez karakterler, Latin harfli adda çevrilmemiş harf.
- **Mükerrer kayıtlar:** aynı vergi numarası birden çok kayıtta; aynı ad + kuruluş tarihi + şehir.
- **Tarih/sayı biçimleri:** gelecekte ya da 1850'den önce kuruluş tarihi, 0–100 dışında hisse oranı, makul
  olmayan finansal değerler.

Sorunlu kayıtlardan örnekler, kayıt kimliği ve sorunlu değerle raporda gösterilir. HATA seviyesinde bir bulgu
varsa komut 1 koduyla çıkar.

## Web arayüzü

`corpreg ui` (ya da `docker compose up -d ui`) → `http://localhost:8000`. Yalnız veritabanından okur; kaynaklara
istek atmaz. Yalnız bu bilgisayardan erişilir.

- **Genel bakış:** ülke başına kayıt sayıları, durumlar, son çalıştırmalar.
- **Şirket arama:** ad (işaretsiz de), kayıt numarası ya da vergi numarası; ülke, durum, hukuki tür, şehir ve
  kuruluş yılı filtreleri; sonuçları CSV indirme.
- **Kişi arama:** yönetici/ortak adına göre; kişinin bağlı olduğu şirketler.
- **Şirket sayfası:** bütün alanlar, yöneticiler, ilanlar, finansallar, değişiklik geçmişi, kaynağa bağlantı.
- **Son değişiklikler**, **taramalar** ve **doğrulama özeti** sayfaları.
- **JSON API:** `/api/status`, `/api/stats`, `/api/companies`, `/api/companies/{record_id}`, `/api/people`,
  `/api/changes`, `/api/runs` (belgeler: `/api/docs`).

## Testler

```bash
docker compose up -d db
pytest
```

Testler internete çıkmaz (kaynaklar sahte sunucularla taklit edilir; örnek kaynak dosyaları `tests/fixtures/`).
Veritabanı testleri `.env`'deki veritabanı adının sonuna `_test` eklenmiş ayrı bir veritabanı kullanır
(ör. `corpreg_test`); yoksa otomatik oluşturulur. Asıl veritabanına dokunulmaz.

## Proje yapısı

```
src/corpreg/
  cli.py            komut satırı (corpreg ...)
  runner.py         ortak çalıştırma akışı: kilit, checkpoint, toplu yazma, "görünmeyen" işaretleme
  upsert.py         yalnız yeni/değişen kayıtları yazma, company_history
  hashing.py        content_hash
  http.py           hız limiti, yeniden deneme, Retry-After / X-RateLimit
  records.py        ortak kayıt biçimi
  translit.py       transliterasyon
  validate.py       doğrulama özeti
  export.py         JSONL / CSV dışa aktarma
  countries/        ülke modülleri: rs.py, ge.py, bg.py (+ bg_parse.py, bg_portal.py), am.py (+ am_discovery.py)
  reference/        Sırbistan faaliyet adları, Ermenistan arama planı
  web/              arayüz (FastAPI + Jinja2)
  migrations/       veritabanı şeması (Alembic)
tests/              birim ve uçtan uca testler
samples/            örnek çıktılar ve doğrulama özeti
scripts/            hazır veri paketini hazırlama (make_data_release.sh)
config.yaml         kaynak ayarları
.env.example        gizli ayarların şablonu
bg_proxies.example.txt  Bulgaristan proxy listesinin biçimi ve örnekleri
```
