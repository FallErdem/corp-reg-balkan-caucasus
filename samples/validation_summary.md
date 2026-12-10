# Doğrulama Özeti

_Oluşturma: 10.12.2026 07:29 (UTC), `corpreg validate` komutuyla._

Her ülkenin verisi şu açılardan kontrol edildi: boş ve bozuk alanlar, UTF-8 / alfabe bozulması, mükerrer kayıtlar, tarih ve sayı biçimleri. Seviyeler: ✓ sorun yok · bilgi ⚠ uyarı (incelenmeli, beklenebilir) ✗ hata (eşik aşıldı).

## Genel bakış

| Ülke | Kayıt | Sonuç | Hata | Uyarı |
|---|---:|:---:|---:|---:|
| Sırbistan (RS) | 134.203 | · | 0 | 0 |
| Bulgaristan (BG) | 1.038.030 | · | 0 | 0 |
| Gürcistan (GE) | 1.165.021 | ⚠ | 0 | 4 |
| Ermenistan (AM) | 4 | · | 0 | 0 |
| Yunanistan (GR) | – | veri yok | – | – |

## Sırbistan (RS)

**134.203 kayıt.**

### Dikkat edilecekler

Uyarı ya da hata yok.

### Hacim

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| · | Kayıt sayısı | 134.203 |  |
| · | Durum: active | 125.059 (%93,2) |  |
| · | Durum: liquidation | 7.741 (%5,8) |  |
| · | Durum: bankruptcy | 1.403 (%1,0) |  |
| · | Kaynakta artık görünmeyen | 0 (%0,0) | son tam taramada görülmeyen kayıtlar; silinmez, işaretlenir |
| · | Değişiklik geçmişi (company_history) | 0 satır |  |

### Boş alanlar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| · | Vergi no | %0,0 dolu | kaynakta yok |
| ✓ | Ad | %100,0 dolu | her kayıtta olmalı (eşik %99) |
| · | Latin harfli ad | %100,0 dolu |  |
| · | Hukuki tür | %100,0 dolu |  |
| ✓ | Durum | %100,0 dolu | her kayıtta olmalı (eşik %99) |
| · | Kuruluş tarihi | %100,0 dolu |  |
| · | Faaliyet kodu | %100,0 dolu |  |
| · | Adres | %0,0 dolu | kaynakta yok |
| · | Şehir | %100,0 dolu |  |

### Biçim

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Kayıt numarası | 0 kayıt uymuyor (%0,0) | beklenen: APR matični broj (8 hane) |

### UTF-8 / alfabe

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Kodlama bozulması: ad | 0 kayıt |  |
| ✓ | Kodlama bozulması: Latin harfli ad | 0 kayıt |  |
| ✓ | Kodlama bozulması: adres | 0 kayıt |  |
| ✓ | Kodlama bozulması: hukuki tür | 0 kayıt |  |
| ✓ | Kodlama bozulması: şehir | 0 kayıt |  |
| ✓ | Latin harfli adda Latin olmayan harf | 0 kayıt |  |

### Mükerrer kayıtlar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Aynı kayıt numarası | 0 | veritabanında birincil anahtar: tekrar edemez |
| ✓ | Aynı vergi numarası birden çok kayıtta | 0 numara, 0 kayıt |  |
| ✓ | Aynı ad + kuruluş tarihi + şehir | 0 grup, 0 kayıt |  |

### Tarih ve sayılar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Gelecekte kuruluş tarihi | 0 kayıt |  |
| ✓ | 1850 öncesi kuruluş tarihi | 0 kayıt |  |
| ✓ | Finansal: negatif çalışan sayısı | 0 satır |  |
| ✓ | Finansal: 1990 öncesi ya da gelecek yıl | 0 satır |  |

### Çalıştırmalar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| · | Son çalıştırma | full, success, 07.12.2026 14:57 |  |
| · | Son başarılı tarama | full, 07.12.2026 14:58 |  |
| ✓ | Atlanan (bozuk) kayıt | 0 / 134.203 |  |

## Bulgaristan (BG)

**1.038.030 kayıt.**

### Dikkat edilecekler

Uyarı ya da hata yok.

### Hacim

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| · | Kayıt sayısı | 1.038.030 |  |
| · | Durum: active | 988.439 (%95,2) |  |
| · | Durum: dissolved | 36.954 (%3,6) |  |
| · | Durum: liquidation | 11.404 (%1,1) |  |
| · | Durum: bankruptcy | 1.233 (%0,1) |  |
| · | Kaynakta artık görünmeyen | 0 (%0,0) | son tam taramada görülmeyen kayıtlar; silinmez, işaretlenir |
| · | Değişiklik geçmişi (company_history) | 2.272.625 satır |  |

### Boş alanlar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| · | Vergi no | %100,0 dolu |  |
| ✓ | Ad | %100,0 dolu | her kayıtta olmalı (eşik %99) |
| · | Latin harfli ad | %100,0 dolu |  |
| · | Hukuki tür | %100,0 dolu |  |
| ✓ | Durum | %100,0 dolu | her kayıtta olmalı (eşik %99) |
| · | Kuruluş tarihi | %26,0 dolu |  |
| · | Faaliyet kodu | %5,3 dolu |  |
| · | Adres | %33,6 dolu |  |
| · | Şehir | %33,6 dolu |  |

### Biçim

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Kayıt numarası | 0 kayıt uymuyor (%0,0) | beklenen: EIK (9 hane; alt birimlerde 13 hane) |
| ✓ | Vergi numarası | 0 kayıt uymuyor (%0,0) | beklenen: EIK ile aynı |

### UTF-8 / alfabe

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Kodlama bozulması: ad | 0 kayıt |  |
| ✓ | Kodlama bozulması: Latin harfli ad | 0 kayıt |  |
| ✓ | Kodlama bozulması: adres | 0 kayıt |  |
| ✓ | Kodlama bozulması: hukuki tür | 0 kayıt |  |
| ✓ | Kodlama bozulması: şehir | 0 kayıt |  |
| ✓ | Latin harfli adda Latin olmayan harf | 0 kayıt |  |

### Mükerrer kayıtlar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Aynı kayıt numarası | 0 | veritabanında birincil anahtar: tekrar edemez |
| ✓ | Aynı vergi numarası birden çok kayıtta | 0 numara, 0 kayıt |  |
| · | Aynı ad + kuruluş tarihi + şehir | 3 grup, 6 kayıt | olası mükerrer; farklı kayıt numaralı ayrı tüzel kişiler de olabilir |

_Aynı ad + kuruluş tarihi + şehir, örnekler:_

- ВЕКИЛСКИ И СИЕ \| 2022-03-09 \| София → BG:206855937, BG:206856100
- СДРУЖЕНИЕ КЛУБ ПО ЕЛЕКТРОННИ СПОРТОВЕ ТАКТИКАЛ КРЮ \| 2021-09-29 \| София → BG:206667878, BG:206668236
- ФОНДАЦИЯ ЗА РАЗВИТИЕ НА ПРАВНИ ИЗСЛЕДВАНИЯ В БЪЛГАРИЯ \| 2021-05-27 \| София → BG:206524503, BG:206526482

### Tarih ve sayılar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Gelecekte kuruluş tarihi | 0 kayıt |  |
| ✓ | 1850 öncesi kuruluş tarihi | 0 kayıt |  |
| ✓ | Hisse oranı 0-100 dışında | 0 kişi |  |
| · | Hisse toplamı %100'ü aşan şirket | 956 şirket | kaynak eski ve yeni ortakları birlikte verebilir |

### Çalıştırmalar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| · | Son çalıştırma | full, success, 10.12.2026 07:17 |  |
| · | Son başarılı tarama | full, 10.12.2026 07:26 |  |
| ✓ | Atlanan (bozuk) kayıt | 0 / 1.038.030 |  |

## Gürcistan (GE)

**1.165.021 kayıt.**

### Dikkat edilecekler

- ⚠ **Kayıt numarası:** 23 kayıt uymuyor (<%0,1) — beklenen: 9 hane; bireysel girişimcide 10-11 hane. Kaynakta bu biçime uymayan az sayıda eski kayıt var: hepsi pasif, vergi numarası ve hukuki türü boş; numara kaynaktaki gibi bırakıldı
  - `GE:1270730`: 1270730
  - `GE:14089408`: 14089408
  - `GE:1479920`: 1479920
  - `GE:1622476`: 1622476
  - `GE:17433597`: 17433597
- ⚠ **Kodlama bozulması: ad:** 4 kayıt — kaynakta da böyle (Geostat API): „ “ tırnakları 'â€ž ... â€œ' olarak geliyor; değiştirilmedi
  - `GE:204779597`: ბინათმესაკუთრეთა ამხანაგობა â€žთავისუფლების მოედანი - 4/2ბâ€œ
  - `GE:205761460`: ამხანაგობა â€žბესკო ჯგუფიâ€œ
  - `GE:246008813`: ერთობლივი საქმიანობის ამხანაგობა â€žმშენებლები 41â€œ
  - `GE:415030031`: მოქალაქეთა პოლიტიკური გაერთიანება â€žსამოქალაქო პლატფორმა - ახალი საქართველოâ€œ
- ⚠ **Kodlama bozulması: Latin harfli ad:** 4 kayıt — kaynaktaki bozuk tırnaklar ('â€ž ... â€œ') ad çevrilirken aynen kalıyor
  - `GE:204779597`: Binatmesakutreta Amkhanagoba â€Žtavisuplebis Moedani - 4/2bâ€œ
  - `GE:205761460`: Amkhanagoba â€Žbesko Jgupiâ€œ
  - `GE:246008813`: Ertoblivi Sakmianobis Amkhanagoba â€Žmsheneblebi 41â€œ
  - `GE:415030031`: Mokalaketa Politikuri Gaertianeba â€Žsamokalako Platporma - Akhali Sakartveloâ€œ
- ⚠ **Kodlama bozulması: adres:** 10.728 kayıt — kaynakta da böyle (Geostat API): ev numarası önündeki işaret 'Â¿' olarak geliyor; değiştirilmedi
  - `GE:100009214`: ქ. თბილისის ნაძალადევის რაიონში / დეპოს Â¿13
  - `GE:10001003544`: ბოლნისის რაიონში / Â¿ 104
  - `GE:10001025510`: ქ. თბილისის საბურთალოს რაიონში / 6 ბალანჩივაძის ქ. Â¿26
  - `GE:10001028726`: ბოლნისის რაიონში / დაბა კაზრეთი Â¿9/1 ბ.24
  - `GE:10001051712`: ბოლნისის რაიონში / სულხან-საბას ქ. Â¿81

### Hacim

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| · | Kayıt sayısı | 1.165.021 |  |
| · | Durum: inactive | 859.241 (%73,8) |  |
| · | Durum: active | 305.780 (%26,2) |  |
| · | Kaynakta artık görünmeyen | 0 (%0,0) | son tam taramada görülmeyen kayıtlar; silinmez, işaretlenir |
| · | Değişiklik geçmişi (company_history) | 1.102 satır |  |

### Boş alanlar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| · | Vergi no | %100,0 dolu |  |
| ✓ | Ad | %100,0 dolu | her kayıtta olmalı (eşik %99) |
| · | Latin harfli ad | %100,0 dolu |  |
| · | Hukuki tür | %100,0 dolu |  |
| ✓ | Durum | %100,0 dolu | her kayıtta olmalı (eşik %99) |
| · | Kuruluş tarihi | %100,0 dolu |  |
| · | Faaliyet kodu | %50,9 dolu |  |
| · | Adres | %99,9 dolu |  |
| · | Şehir | %100,0 dolu |  |

### Biçim

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ⚠ | Kayıt numarası | 23 kayıt uymuyor (<%0,1) | beklenen: 9 hane; bireysel girişimcide 10-11 hane. Kaynakta bu biçime uymayan az sayıda eski kayıt var: hepsi pasif, vergi numarası ve hukuki türü boş; numara kaynaktaki gibi bırakıldı |
| ✓ | Vergi numarası | 0 kayıt uymuyor (%0,0) | beklenen: 9 haneli kimlik kodu ya da bireysel girişimcide 11 haneli kişisel numara |

### UTF-8 / alfabe

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ⚠ | Kodlama bozulması: ad | 4 kayıt | kaynakta da böyle (Geostat API): „ “ tırnakları 'â€ž ... â€œ' olarak geliyor; değiştirilmedi |
| ⚠ | Kodlama bozulması: Latin harfli ad | 4 kayıt | kaynaktaki bozuk tırnaklar ('â€ž ... â€œ') ad çevrilirken aynen kalıyor |
| ⚠ | Kodlama bozulması: adres | 10.728 kayıt | kaynakta da böyle (Geostat API): ev numarası önündeki işaret 'Â¿' olarak geliyor; değiştirilmedi |
| ✓ | Kodlama bozulması: hukuki tür | 0 kayıt |  |
| ✓ | Kodlama bozulması: şehir | 0 kayıt |  |
| ✓ | Latin harfli adda Latin olmayan harf | 0 kayıt |  |

### Mükerrer kayıtlar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Aynı kayıt numarası | 0 | veritabanında birincil anahtar: tekrar edemez |
| · | Aynı vergi numarası birden çok kayıtta | 632 numara, 1.268 kayıt | aynı kişinin birden çok bireysel girişimi, şubeler gibi meşru durumlar olabilir |
| · | Aynı ad + kuruluş tarihi + şehir | 538 grup, 1.186 kayıt | olası mükerrer; farklı kayıt numaralı ayrı tüzel kişiler de olabilir |

_Aynı vergi numarası birden çok kayıtta, örnekler:_

- 18001014316 → GE:100069765, GE:102131186, GE:134202003, GE:136082851
- 01024002402 → GE:102055936, GE:103847795, GE:111364032
- 01030004139 → GE:102261204, GE:102937075, GE:1030004139
- 00000000083 → GE:100033955, GE:142261727
- 00000000119 → GE:100033081, GE:142262085

_Aynı ad + kuruluş tarihi + şehir, örnekler:_

- შესასწორებელი \| 1995-01-01 \| ქ. ქუთაისი → GE:215420331, GE:215433354, GE:215594248, GE:215597996, GE:215599305, GE:215606850, GE:215…
- უცნობი \| 1995-01-01 \| ქ. ქუთაისი → GE:229649252, GE:229649362, GE:229649610, GE:229650352, GE:229654391
- შპს ფოლადის სახლი \| 2025-05-13 \| ქ. თბილისი → GE:406515365, GE:406515409, GE:406515436, GE:406515445
- მარო მახნიაშვილი \| 1996-11-02 \| თელავის მუნიციპალიტეტი → GE:131203017, GE:131203115, GE:131203384
- საწარმო ინდ. \| 1996-04-11 \| ზუგდიდის მუნიციპალიტეტი → GE:119992963, GE:119992972, GE:119993034

### Tarih ve sayılar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Gelecekte kuruluş tarihi | 0 kayıt |  |
| ✓ | 1850 öncesi kuruluş tarihi | 0 kayıt |  |
| ✓ | Hisse oranı 0-100 dışında | 0 kişi |  |
| · | Hisse toplamı %100'ü aşan şirket | 934 şirket | kaynak eski ve yeni ortakları birlikte verebilir |

### Çalıştırmalar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| · | Son çalıştırma | full, success, 08.12.2026 13:00 |  |
| · | Son başarılı tarama | full, 08.12.2026 13:36 |  |
| ✓ | Atlanan (bozuk) kayıt | 0 / 1.165.021 |  |

## Ermenistan (AM)

**4 kayıt.**

### Dikkat edilecekler

Uyarı ya da hata yok.

### Hacim

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| · | Kayıt sayısı | 4 |  |
| · | Durum: active | 2 (%50,0) |  |
| · | Durum: dissolved | 2 (%50,0) |  |
| · | Kaynakta artık görünmeyen | 0 (%0,0) | son tam taramada görülmeyen kayıtlar; silinmez, işaretlenir |
| · | Değişiklik geçmişi (company_history) | 0 satır |  |

### Boş alanlar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| · | Vergi no | %100,0 dolu |  |
| ✓ | Ad | %100,0 dolu | her kayıtta olmalı (eşik %99) |
| · | Latin harfli ad | %100,0 dolu |  |
| · | Hukuki tür | %100,0 dolu |  |
| ✓ | Durum | %100,0 dolu | her kayıtta olmalı (eşik %99) |
| · | Kuruluş tarihi | %100,0 dolu |  |
| · | Faaliyet kodu | %0,0 dolu | kaynakta yok |
| · | Adres | %100,0 dolu |  |
| · | Şehir | %100,0 dolu |  |

### Biçim

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Kayıt numarası | 0 kayıt uymuyor (%0,0) | beklenen: ofis.tür.sıra (bireyselde ofis.sıra) |
| ✓ | Vergi numarası | 0 kayıt uymuyor (%0,0) | beklenen: 8 hane (ՀՎՀՀ) |

### UTF-8 / alfabe

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Kodlama bozulması: ad | 0 kayıt |  |
| ✓ | Kodlama bozulması: Latin harfli ad | 0 kayıt |  |
| ✓ | Kodlama bozulması: adres | 0 kayıt |  |
| ✓ | Kodlama bozulması: hukuki tür | 0 kayıt |  |
| ✓ | Kodlama bozulması: şehir | 0 kayıt |  |
| ✓ | Latin harfli adda Latin olmayan harf | 0 kayıt |  |

### Mükerrer kayıtlar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Aynı kayıt numarası | 0 | veritabanında birincil anahtar: tekrar edemez |
| ✓ | Aynı vergi numarası birden çok kayıtta | 0 numara, 0 kayıt |  |
| ✓ | Aynı ad + kuruluş tarihi + şehir | 0 grup, 0 kayıt |  |

### Tarih ve sayılar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| ✓ | Gelecekte kuruluş tarihi | 0 kayıt |  |
| ✓ | 1850 öncesi kuruluş tarihi | 0 kayıt |  |

### Çalıştırmalar

| | Kontrol | Sonuç | Not |
|:---:|---|---|---|
| · | Son çalıştırma | full, running, 08.12.2026 12:27 |  |
