"""Bugün listeye eklenen ilanlardan Instagram görsellerini ve metnini hazırlar.

Kullanım: hazirla.py ilanlar.json durum.json cikti_klasoru [--gun YYYY-MM-DD]
durum.json daha önce paylaşılan ilanları tutar. Paylaşım yapmaz.
"""
import argparse, collections, datetime as dt, html, json, os, pathlib, re, shutil, subprocess, sys
from PIL import Image

BURA = pathlib.Path(__file__).resolve().parent
AYLAR = "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split()
GUNLER = "Pazartesi Salı Çarşamba Perşembe Cuma Cumartesi Pazar".split()
DUZEY = {"ilkogretim": "ilköğretim", "lise": "lise", "onlisans": "önlisans", "lisans": "lisans",
         "yuksekLisans": "yüksek lisans", "doktora": "doktora"}
EN_COK_KISI = 1000      # Tek ilanda bundan büyük sayı okuma hatası sayılır.
EN_COK_GUN = 200        # Son başvuru bundan uzaksa tarih şüpheli sayılır.
EN_COK_KART = 12        # Ayrı ayrı gösterilen ilan; kalanı tabloya geçer.
UNUTMA_GUNU = 30


def tarih(s):
    return dt.date.fromisoformat(s) if s else None


def gun_ay(d):
    return f"{d.day} {AYLAR[d.month - 1]}"


def binlik(n):
    return f"{n:,}".replace(",", ".")


def ortak_kaynak(x):
    """Portal bütün ilanlarına aynı adresi verir, o adres ilanı ayırt etmez."""
    return re.fullmatch(r"https?://[^/]+/?", x["kaynak"]) is not None


def ilan_izi(x):
    """Aynı ilanı kaynağından bağımsız tanıyan izler."""
    k, il = x["kurum"], x.get("il", "")
    unvan = "/".join(sorted({y["unvan"] for y in x["kadrolar"]}))
    return [f"{k}|{il}|{unvan}", f"{k}|{il}|{x.get('baslangic', '')}|{x.get('sonBasvuru', '')}"]


def anahtarlar(x):
    """İlan için duruma yazılan anahtarlar. Kendi adresi olan ilanın izleri "rg:" ile
    başlar; böylece aynı kurumun iki ayrı Resmî Gazete ilanı birbirine karışmaz."""
    if ortak_kaynak(x):
        return ilan_izi(x)
    return [f"{x['kurum']}|{x['kaynak']}"] + ["rg:" + i for i in ilan_izi(x)]


def goruldu(x, gorulen):
    """Sonradan düzeltilen sayı, unvan ya da tarih, ya da portal ilanının Resmî Gazete'ye
    bağlanması (ve tersi) ilanı yeniden paylaştırmaz."""
    iz = ilan_izi(x)
    aday = iz + ["rg:" + i for i in iz] if ortak_kaynak(x) else [f"{x['kurum']}|{x['kaynak']}"] + iz
    return any(a in gorulen for a in aday)


def yeni_ilanlar(ilanlar, gorulen, gun):
    return [x for x in ilanlar if not goruldu(x, gorulen)
            and not (x.get("sonBasvuru") and tarih(x["sonBasvuru"]) < gun)]


def sade_kurum(ad):
    """Kaynaklar aynı kurumu farklı yazar: "A.Ş." ile "Anonim Şirketi", "Genel Müdürlüğü" ile "Genelmüdürlüğü"."""
    ad = ad.replace("İ", "i").replace("I", "ı").lower()
    ad = re.sub(r"a\.\s?ş\.?|anonim şirketi|genel\s?müdürlüğü|^t\.c\.", "", ad)
    ad = ad.replace("devlet demiryolları", "tcdd")
    return re.sub(r"\W", "", ad)


def ayikla_iki_kaynak(ilanlar, gorulen):
    """Bir işçi alımı hem İŞKUR'da hem Resmî Gazete ya da portalda çıkar; iki kez sayılmasın.
    Kurumu ve son günü aynı olanlardan sayısı büyük olan kaynak kalır, eşitse İŞKUR dışındaki.
    Kaynaklardan biri önceden görüldüyse alım yeni değildir, ikisi de çıkar."""
    grup = collections.defaultdict(lambda: ([], []))
    for x in ilanlar:
        if x["tur"] == "isci" and x.get("sonBasvuru"):
            grup[sade_kurum(x["kurum"]), x["sonBasvuru"]]["iskur.gov.tr" in x["kaynak"]].append(x)
    at = set()
    toplam = lambda g: sum(k.get("adet") or 0 for x in g for k in x["kadrolar"])
    for diger, iskur in grup.values():
        if diger and iskur:
            if any(goruldu(x, gorulen) for x in diger + iskur):
                fazla = diger + iskur
            else:
                fazla = diger if toplam(iskur) > toplam(diger) else iskur
            at.update(map(id, fazla))
    return [x for x in ilanlar if id(x) not in at]


def denetle(x, gun):
    """Sayı ve tarihi yalnızca güvenilir görünüyorsa döndürür: (kisi, son, nedenler)."""
    nedenler = []
    adetler = [k.get("adet") for k in x["kadrolar"]]
    kisi = sum(a or 0 for a in adetler)
    if any(not isinstance(a, int) or a < 1 for a in adetler):
        kisi = None
        nedenler.append("kişi sayısı eksik")
    elif kisi > EN_COK_KISI:
        nedenler.append(f"kişi sayısı çok büyük: {kisi}")
        kisi = None
    son, bas = tarih(x.get("sonBasvuru")), tarih(x.get("baslangic"))
    if son is None:
        nedenler.append("son başvuru yok")
    elif (son - gun).days > EN_COK_GUN or (bas and bas > son):
        nedenler.append(f"son başvuru şüpheli: {bas} - {son}")
        son = None
    basliklar = " ".join(s.get("baslik", "") for k in x["kadrolar"] for s in k["sartlar"]).lower()
    if "son başvuru" in basliklar or "başvuru tarihi" in basliklar or "başvuru süresi" in basliklar:
        nedenler.append("listede tarih için doğrulama notu var")
        son = None
    if x.get("supheli"):
        kodlar = {n.strip() for n in str(x.get("neden", "")).split(",")}
        nedenler.append("listede şüpheli işaretli: " + ", ".join(sorted(kodlar)))
        if kodlar - {"tarih_uyusmuyor", "tarih_hesap"}:
            kisi = None
        if kodlar - {"sayi_uyusmuyor"}:
            son = None
    if x.get("sayiDogrulanmadi"):       # Sayı yalnızca portal başlığında var: yazma, ama hata da sayma.
        kisi = None
    return kisi, son, nedenler


def e(s):
    return html.escape(str(s))


def ogrenim(x):
    d = {s.get("duzey") for k in x["kadrolar"] for s in k["sartlar"] if s["t"] == "ogrenim"}
    if not all(any(s["t"] == "ogrenim" and s.get("duzey") for s in k["sartlar"]) for k in x["kadrolar"]):
        return "Şartlar ilanda"
    ad = [v for k, v in DUZEY.items() if k in d]
    if not ad:
        return "Şartlar ilanda"
    m = ad[0] if len(ad) == 1 else ", ".join(ad[:-1]) + " ve " + ad[-1]
    return ("İ" if m[0] == "i" else m[0].upper()) + m[1:] + " mezunları. Diğer şartlar ilanda."


def baslik(x):
    u = list(dict.fromkeys(k["unvan"] for k in x["kadrolar"]))
    return u[0] if len(u) == 1 else ", ".join(u[:2]) + (f" ve {len(u) - 2} unvan daha" if len(u) > 2 else "")


def yaprak(son):
    if son is None:
        return '<div class="d yok"><b>Son gün</b><i>ilandan bak</i></div>'
    return f'<div class=d><div class=n>{son.day}</div><b>{AYLAR[son.month - 1]}</b><i>son başvuru</i></div>'


def kart(o):
    x = o["x"]
    kurum = kisalt(x["kurum"]) + (f", {x['il']}" if x.get("il") else "")
    kisi = f"{binlik(o['kisi'])} kişi" if o["kisi"] else "Kişi sayısı ilanda"
    bas = tarih(x.get("baslangic"))
    if bas and bas > o["gun"] and o["son"]:
        kisi += f", başvuru {gun_ay(bas)} günü başlıyor"
    return (f'<div class=r>{yaprak(o["son"])}<div class=t><h2>{e(baslik(x))}</h2><p class=c2>{e(kurum)}</p>'
            f'<p class=k>{e(kisi)}</p><p class=c1>{e(ogrenim(x))}</p></div></div>')


def tablo(satirlar):
    """satirlar: (son, ad, kisi) listesi; aynı son günü olanlar bir takvim yaprağında."""
    grup = collections.OrderedDict()
    for son, ad, kisi in satirlar:
        grup.setdefault(son, []).append((ad, kisi))
    return "<hr>".join(
        f'<div class=r>{yaprak(son)}<div class=t>' + "".join(
            f'<div class=a><em>{e(ad)}</em><span>{binlik(k) if k else "sayı ilanda"}</span></div>' for ad, k in g)
        + "</div></div>" for son, g in grup.items())


def bol_tablo(satirlar):
    """Bir görsele en çok 7 satır ve 3 takvim yaprağı sığar. Kısa gruplar da yaprak kadar yer tutar."""
    sayfa, yuk, sonraki = [], 0, []
    grup = collections.OrderedDict()
    for s in satirlar:
        grup.setdefault(s[0], []).append(s)
    parcalar = [g[i:i + 7] for g in grup.values() for i in range(0, len(g), 7)]
    for p in parcalar:
        y = max(sum(130 if len(a) > 27 else 84 for _, a, _ in p), 84 if p[0][0] is None else 270) + 40
        if sayfa and yuk + y > 1000:
            sonraki.append(sayfa)
            sayfa, yuk = [], 0
        sayfa = sayfa + p
        yuk += y
    return sonraki + ([sayfa] if sayfa else [])


def topla(ogeler):
    """Aynı kurumun ilanlarını, son günü de aynıysa tek satırda toplar."""
    t = collections.OrderedDict()
    for o in ogeler:
        a = t.setdefault((o["son"], o["x"]["kurum"]), [0, True])
        a[0] += o["kisi"] or 0
        a[1] = a[1] and bool(o["kisi"])
    return [(s, k, n if tam else None) for (s, k), (n, tam) in t.items()]


def kisalt(ad, akademik=False):
    ad = re.sub(r"^(T\.C\.|İhsan Doğramacı) ", "", ad)
    if akademik:
        ad = re.sub(r" Üniversitesi$", "", ad)
    return re.sub(r" Belediye Başkanlığı$", " Belediyesi", re.sub(r"İşletmesi (Genel|Merkez) Müdürlüğü$", "İşletmesi", ad))


def ust(b, alt):
    return f"<div class=h><h1>{e(b)}</h1><p>{e(alt)}</p></div>"


def kisi_yazi(ogeler):
    n = sum(o["kisi"] or 0 for o in ogeler)
    tam = all(o["kisi"] for o in ogeler)
    return (f"{binlik(n)} kişi" if tam else f"en az {binlik(n)} kişi") if n else ""


def sayfalar(ogeler, gun):
    akademik = [o for o in ogeler if o["x"]["tur"] == "akademik"]
    isci = [o for o in ogeler if o["x"]["tur"] == "isci"]
    diger = [o for o in ogeler if o["x"]["tur"] not in ("akademik", "isci")]
    if len(isci) <= 3:
        diger, isci = diger + isci, []
    sira = lambda o: (o["son"] or dt.date.max, -(o["kisi"] or 0))
    diger.sort(key=sira)
    kartlar, fazla = diger[:EN_COK_KART], diger[EN_COK_KART:]
    s = []
    adet = -(-len(kartlar) // 3)                # Son görselde tek ilan kalmasın diye eşit bölünür.
    for i in range(adet):
        g = kartlar[i * len(kartlar) // adet:(i + 1) * len(kartlar) // adet]
        kurumlar = {o["x"]["kurum"] for o in g}
        b = kisalt(g[0]["x"]["kurum"]) if len(kurumlar) == 1 else "Kurum ilanları"
        if len(b) > 26:
            b = "Kurum ilanları"
        s.append(ust(b, kisi_yazi(g) or "Kişi sayısı ilanlarda") + f'<div class=l>{"<hr>".join(map(kart, g))}</div>')
    for ad, alt, g in (("Diğer kurumlar", "", fazla), ("İşçi kadroları", "İŞKUR ve kurum ilanları", isci),
                       ("Üniversiteler", "Akademik kadrolar", akademik)):
        satir = sorted(topla(g), key=lambda r: (r[0] or dt.date.max, -(r[2] or 0)))
        satir = [(a, kisalt(b, g is akademik), c) for a, b, c in satir]
        alt = ", ".join(filter(None, [alt, kisi_yazi(g)]))
        s += [ust(ad, alt) + f'<div class=l>{tablo(p)}</div>' for p in bol_tablo(satir)]
    atlanan = max(0, len(s) - 8)
    s = s[:8]                                   # Kapak ve kapanışla en çok 10 görsel.
    kurum = len({o["x"]["kurum"] for o in ogeler})
    n = len(s) + 2
    ayak = lambda i: f"<div class=f><b>Kadro Takip</b><span>{i}/{n}</span></div>"
    kapak = (f'<div class=kapak><div class=kt><span>{AYLAR[gun.month - 1]} {gun.year}</span><span>{GUNLER[gun.weekday()]}</span></div>'
             f'<div class="n buyuk">{gun.day}</div><div class=ka><h1>Listeye yeni eklenen kadrolar</h1>'
             f'<p>{", ".join(filter(None, [f"{kurum} kurum", kisi_yazi(ogeler)]))}</p></div>'
             f'<div class=f><b>Kadro Takip</b><span>Kaydır</span></div></div>')
    ek = "Yer kalmadığı için bazı ilanlar burada yok. " if atlanan else ""
    son = ('<div class="h son"><h1>Son günü kaçırma</h1><p>Yeni kadrolar için takip et, sana uyan ilanı kaydet.</p></div>'
           f'<div class=not><b>Başvurmadan önce resmî ilanı oku.</b><br>{ek}Kaynak: Resmî Gazete, Kamu İlan Portalı ve İŞKUR. '
           'Liste otomatik hazırlanır, hata ya da eksik olabilir. Kadro Takip resmî bir kurum hesabı değildir.</div>' + ayak(n))
    return [kapak] + [g + ayak(i) for i, g in enumerate(s, 2)] + [son]


def metin(ogeler, gun):
    ks = collections.OrderedDict()
    for o in ogeler:
        ks.setdefault(o["x"]["kurum"], []).append(o)
    ks = dict(sorted(ks.items(), key=lambda t: -sum(o["kisi"] or 0 for o in t[1])))
    s = [f"{gun_ay(gun)} {gun.year}: listeye yeni eklenen kadrolar. "
         + ", ".join(filter(None, [f"{len(ks)} kurum", kisi_yazi(ogeler)])) + ".", ""]
    for k, g in list(ks.items())[:10]:
        sonlar = sorted({o["son"] for o in g if o["son"]})
        t = f"Son başvuru {gun_ay(sonlar[0])}" if len(sonlar) == 1 and all(o["son"] for o in g) else "Son günler ilanlarda"
        s.append(f"• {k}: {kisi_yazi(g) or 'kişi sayısı ilanda'}. {t}")
    if len(ks) > 10:
        s.append(f"• {len(ks) - 10} kurum daha")
    s += ["", "Sana uyan ilanı kaydet, başvurmadan önce resmî ilandaki şartları oku.", "",
          "Kaynak: Resmî Gazete, Kamu İlan Portalı ve İŞKUR. Liste otomatik hazırlanır, hata ya da eksik olabilir. "
          "Kadro Takip resmî bir kurum hesabı değildir.", "", "#kadro #memuralımı #kpss #kamupersonelalımı #sözleşmelipersonel"]
    return "\n".join(s)[:2200]


def ciz(govdeler, cikti):
    tarayici = next((p for p in map(shutil.which, ("google-chrome", "chromium", "chromium-browser")) if p), None)
    if not tarayici:
        sys.exit("Chrome bulunamadı")
    css = (BURA / "stil.css").read_text(encoding="utf-8")
    gecici = BURA / "_gecici"
    gecici.mkdir(exist_ok=True)
    try:
        for i, g in enumerate(govdeler, 1):
            h, p = gecici / f"{i}.html", gecici / f"{i}.png"
            h.write_text(f"<!doctype html><html lang=tr><meta charset=utf-8><style>{css}</style><body>{g}", encoding="utf-8")
            subprocess.run([tarayici, "--headless", "--no-sandbox", "--hide-scrollbars", "--force-device-scale-factor=1",
                            "--allow-file-access-from-files", "--window-size=1080,1350", f"--screenshot={p}", h.as_uri()],
                           check=True, capture_output=True, timeout=90)
            im = Image.open(p).convert("RGB")
            assert im.size == (1080, 1350), im.size
            im.save(cikti / f"{i:02}.jpg", quality=92)
    finally:
        shutil.rmtree(gecici, ignore_errors=True)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("liste"); a.add_argument("durum"); a.add_argument("cikti"); a.add_argument("--gun")
    a.add_argument("--deneme", action="store_true", help="durumu yok sayıp en son yayımlanan ilanları çizer")
    a = a.parse_args()
    veri = json.loads(pathlib.Path(a.liste).read_text(encoding="utf-8"))
    # İŞKUR'da il il de bulunan alımların toplu kaydı listede ayrı bölümdedir; hangisinin
    # kullanılacağına ayikla_iki_kaynak karar verir.
    veri["ilanlar"] = veri.get("toplu", []) + veri["ilanlar"]
    gun = tarih(a.gun) or dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date()
    yol = pathlib.Path(a.durum)
    durum = json.loads(yol.read_text(encoding="utf-8")) if yol.exists() else None
    cikti = pathlib.Path(a.cikti); cikti.mkdir(parents=True, exist_ok=True)

    def bitir(sonuc, neden, **ek):
        (cikti / "sonuc.json").write_text(json.dumps({"sonuc": sonuc, "neden": neden, "gun": str(gun), **ek}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(sonuc, "-", neden)

    if a.deneme:
        son_yayin = max(x["yayin"] for x in veri["ilanlar"] if x.get("yayin", "9") <= veri["alinma"])
        gun = tarih(veri["alinma"])
        durum = {"gorulen": {k: "" for x in veri["ilanlar"] if x.get("yayin") != son_yayin for k in anahtarlar(x)[:1]}}
    if veri["alinma"] != str(gun):
        return bitir("yok", f"liste bugünün değil: {veri['alinma']}")
    hepsi = {k: str(gun) for x in veri["ilanlar"] for k in anahtarlar(x)}
    if durum is None:
        return bitir("ilk", "ilk çalışma, bugünkü liste başlangıç sayıldı", gorulen=hepsi)
    if durum.get("son_paylasim") == str(gun):
        return bitir("yok", "bugün zaten paylaşıldı")
    # Elle hazırlanmış gönderi varsa o gün için o kullanılır: instagram/hazir/YYYY-MM-DD/
    elle = BURA / "hazir" / str(gun)
    if not a.deneme and (elle / "metin.txt").exists():
        for p in [*sorted(elle.glob("*.jpg")), elle / "metin.txt"]:
            shutil.copy(p, cikti / p.name)
        return bitir("hazir", "elle hazırlanmış gönderi", gorulen=durum["gorulen"] | hepsi)
    # Listeden kısa süre düşüp dönen ilan yeniden "yeni" sayılmasın.
    esik = str(gun - dt.timedelta(days=UNUTMA_GUNU))
    gorulen = {k: v for k, v in durum["gorulen"].items() if v >= esik} | hepsi
    yeni = yeni_ilanlar(ayikla_iki_kaynak(veri["ilanlar"], durum["gorulen"]), durum["gorulen"], gun)
    if not yeni:
        return bitir("yok", "yeni ilan yok", gorulen=gorulen)
    ogeler, uyari = [], []
    for x in yeni:
        kisi, son, neden = denetle(x, gun)
        ogeler.append({"x": x, "kisi": kisi, "son": son, "gun": gun})
        if neden:
            uyari.append(f"{x['kurum']} / {baslik(x)}: {'; '.join(neden)}")
    # Çoğu ilan sorunluysa hata büyük olasılıkla kaynakta ya da okuyucudadır.
    if len(yeni) >= 4 and len(uyari) > len(yeni) / 2:
        return bitir("durdu", f"{len(yeni)} yeni ilanın {len(uyari)} tanesi şüpheli, paylaşılmadı", uyari=uyari)
    ciz(sayfalar(ogeler, gun), cikti)
    (cikti / "metin.txt").write_text(metin(ogeler, gun), encoding="utf-8")
    bitir("hazir", f"{len(yeni)} yeni ilan", uyari=uyari, gorulen=gorulen)


if __name__ == "__main__":
    main()
