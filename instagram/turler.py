"""Günün üç paylaşımını hazırlar: her biri gönderi (1080x1350) ve hikâye (1080x1920).

gunluk    bugün eklenen bütün ilanlar, kaydırmalı
dokum     büyük bir alımın ya da bir konunun kadro dökümü, tek görsel
akademik  akademik kadrolar, tek görsel

Kullanım: turler.py ilanlar.json durum.json cikti_klasoru [--simdi "YYYY-MM-DD HH:MM"]
Zamanı gelmiş ya da gelmek üzere olan ve bugün tamamlanmamış türler cikti/<tür>/ altına
yazılır. Paylaşım yapmaz. instagram/hazir/<gün>/<tür>/ içindeki dosyalar programın
hazırladıklarının yerine geçer. instagram/dokum/*.json resmî tablodan alınmış dökümlerdir.
"""
import argparse, collections, datetime as dt, html, json, pathlib, re, shutil, subprocess, sys
from PIL import Image
import hazirla as h

BURA = pathlib.Path(__file__).resolve().parent
SAAT = {"gunluk": (10, 0), "dokum": (13, 0), "akademik": (19, 0)}
ERKEN = dt.timedelta(minutes=40)    # Bu kadar önceden hazırlanır, paylas.py saati bekler.
ARA_KONU = 4                        # Aynı konunun dökümü en erken kaç gün sonra yinelenir.
EN_COK_SATIR = 21                   # Akademik görsele sığan satır.
KISA = {"Profesör": "Prof.", "Doçent": "Doç.", "Doktor Öğretim Üyesi": "Dr. Öğr. Üyesi",
        "Araştırma Görevlisi": "Arş. Gör.", "Öğretim Görevlisi": "Öğr. Gör."}
AD = {"memur": "Memur ve sözleşmeli", "belediye": "Belediyeler", "isci": "İşçi", "akademik": "Akademik"}
AKADEMIK = re.compile(r"(?<!orta)öğretim (üye|eleman|gör)|profesör|doçent|araştırma görev|akademik")
NOT = ("Kaynak: Resmî Gazete, Kamu İlan Portalı ve İŞKUR. Liste otomatik hazırlanır, hata ya da eksik olabilir. "
       "Kadro Takip resmî bir kurum hesabı değildir.")
OKU = "Başvurmadan önce resmî ilanı oku."
e, binlik, gun_ay, tarih = html.escape, h.binlik, h.gun_ay, h.tarih


def kucuk(s):
    return s.replace("İ", "i").replace("I", "ı").lower()


def cumle(s):
    return {"i": "İ"}.get(s[:1], s[:1].upper()) + kucuk(s[1:])


# ---------- listeyi okuma

def sayi(x):
    """Kişi sayısı. Portal başlığından gelen "Mimar, 1 Mühendis" gibi unvanlardaki sayılar da toplanır."""
    if x.get("supheli"):
        return None
    t = 0
    for k in x["kadrolar"]:
        u, a = k["unvan"], k.get("adet")
        if x["kurum"] and kucuk(u).startswith(kucuk(x["kurum"])):
            u = u[len(x["kurum"]):]
        ek = [int(n) for n in re.findall(r"\d+", u)]
        if a is None and not ek:
            return None
        t += (a or 0) + sum(ek)
    buyuk = h.EN_COK_KISI * (40 if "Bakanlığı" in x["kurum"] else 1)
    return t if 0 < t <= buyuk else None


def kurum(x):
    ad = h.kisalt(x["kurum"])
    if not ad:
        m = re.match(r"(.+?)\s+\d+\s", x["kadrolar"][0]["unvan"] + " ")
        ad = m[1] if m else "Kurum adı ilanda"
    ad = re.sub(r"^(\S+) İli (?=.+ Belediyesi)", "", ad).replace("Kâtip", "Katip")
    ad = re.sub(r"-([a-zçğıöşü])", lambda m: "-" + {"i": "İ"}.get(m[1], m[1].upper()), ad)
    return (ad.replace("Devlet Demiryolları Taşımacılık A.Ş Genel Müdürlüğü", "TCDD Taşımacılık")
            .replace("TCDD Taşımacılık A.Ş Genel Müdürlüğü", "TCDD Taşımacılık")
            .replace("Tarım ve Orman Bakanlığı Doğa Koruma", "Doğa Koruma")
            .replace("Genelmüdürlüğü", "Genel Müdürlüğü"))


def uni(ad):
    return (ad.replace("İstanbul Üniversitesi-Cerrahpaşa", "İstanbul Ü.-Cerrahpaşa").replace(" Üniversitesi", "")
            .replace("Bilim ve Teknoloji", "BTÜ").replace("Yüksek Teknoloji Enstitüsü", "YTE"))


def unvanlar(x):
    s = []
    for k in x["kadrolar"]:
        u = k["unvan"]
        if x["kurum"] and kucuk(u).startswith(kucuk(x["kurum"])):
            u = u[len(x["kurum"]):]
        if not x["kurum"]:
            u = re.sub(r"^.+?\s\d+\s", "", u)
        u = re.sub(r"\([^)]*\)", " ", u)
        for p in re.split(r",|\d+|\bve\b(?=\s*\d)", u):
            p = cumle(" ".join(re.sub(r"\b[Aa]lacak\b", "", p).split()))
            if s and p.endswith(" memur"):
                p = p[:-6]
            if p and p not in s:
                s.append(p)
    return s or ["Personel"]


def tur(x):
    if x["tur"] in ("isci", "belediye"):
        return x["tur"]
    return "akademik" if all(AKADEMIK.search(kucuk(k["unvan"])) for k in x["kadrolar"]) else "memur"


def ayikla_alt(ilanlar):
    """Aynı ilanın içinde, kadroları başka bir kaydın parçası olan kaydı atar."""
    c = lambda x: collections.Counter((k["unvan"], k.get("adet"), json.dumps(k["sartlar"], sort_keys=True)) for k in x["kadrolar"])
    grup, at = collections.defaultdict(list), set()
    for x in ilanlar:
        if not h.ortak_kaynak(x):
            grup[x["kurum"], x["kaynak"], x.get("sonBasvuru")].append(x)
    for g in grup.values():
        for a in g:
            for b in g:
                if a is not b and 1 < len(a["kadrolar"]) < len(b["kadrolar"]) and not c(a) - c(b):
                    at.add(id(a))
    return [x for x in ilanlar if id(x) not in at]


def topla(ilanlar, gun):
    """(son gün, kurum) başına bir satır: n kişi, tam (sayıların hepsi biliniyor mu), u unvanlar, c dağılım."""
    g = collections.OrderedDict()
    for x in ilanlar:
        _, son, _ = h.denetle(x, gun)
        s = g.setdefault((son, kurum(x)), dict(n=0, tam=True, u=[], c=collections.Counter()))
        n = sayi(x)
        s["n"] += n or 0
        s["tam"] &= n is not None
        s["u"] += [u for u in unvanlar(x) if u not in s["u"]]
        for k in x["kadrolar"]:
            s["c"][k["unvan"] if k["unvan"] in KISA else "?"] += k.get("adet") or 0
    return sorted(((a, b, v) for (a, b), v in g.items()), key=lambda t: (t[0] or dt.date.max, -t[2]["n"]))


def adet(v):
    if not v["n"]:
        return "ilanda"
    return ("" if v["tam"] else "en az ") + binlik(v["n"])


def toplam(satirlar):
    """(sayı, hepsi biliniyor mu)"""
    return sum(v["n"] for *_, v in satirlar), all(v["tam"] for *_, v in satirlar)


def kisi(satirlar):
    n, tam = toplam(satirlar)
    return ("" if tam else "en az ") + binlik(n) + " kişi" if n else "kişi sayısı ilanlarda"


# ---------- açıklama metni

GENEL = {"Personel", "Sözleşmeli personel", "Memur", "İşçi", "Sürekli işçi", "Akademik personel"}
CAGRI = "Kaydet, iş arayan bir arkadaşına gönder."


ILLER = set("""Adana Adıyaman Afyonkarahisar Ağrı Aksaray Amasya Ankara Antalya Ardahan Artvin Aydın Balıkesir Bartın Batman Bayburt Bilecik
Bingöl Bitlis Bolu Burdur Bursa Çanakkale Çankırı Çorum Denizli Diyarbakır Düzce Edirne Elazığ Erzincan Erzurum Eskişehir Gaziantep Giresun
Gümüşhane Hakkari Hatay Iğdır Isparta İstanbul İzmir Kahramanmaraş Karabük Karaman Kars Kastamonu Kayseri Kırıkkale Kırklareli Kırşehir Kilis
Kocaeli Konya Kütahya Malatya Manisa Mardin Mersin Muğla Muş Nevşehir Niğde Ordu Osmaniye Rize Sakarya Samsun Siirt Sinop Sivas Şanlıurfa
Şırnak Tekirdağ Tokat Trabzon Tunceli Uşak Van Yalova Yozgat Zonguldak""".split())


def ve(k):
    return k[0] if len(k) == 1 else ", ".join(k[:-1]) + " ve " + k[-1]


def sade(ad):
    return re.sub(r"( A\.\s?Ş\.?)?( Genel Müdürlüğü)?$", "", ad)


def etiket(ad):
    """Kurum adından etiket: "Konya Büyükşehir Belediyesi" -> #konyabüyükşehirbelediyesi"""
    return "#" + re.sub(r"[^a-zçğıöşü]", "", kucuk(sade(ad)))


def aranan(ilanlar, akademik_=False):
    """Insanların arattığı kelimeler: kadro adları, iller, KPSS türleri. Yalnızca ilanlarda yazanlar."""
    kadro, il, kpss = collections.Counter(), collections.Counter(), set()
    for x in ilanlar:
        if x.get("il") in ILLER:        # Listede bazen ilçe adı yazar.
            il[x["il"]] += 1
        for k in x["kadrolar"]:
            kpss |= {s["tur"] for s in k["sartlar"] if s["t"] == "kpss" and re.fullmatch(r"P\d+", str(s.get("tur") or ""))}
        if tur(x) != "akademik":
            for u in unvanlar(x):
                if u not in GENEL and len(u) <= 40:
                    kadro[u] += sayi(x) or 1
    s = []
    if kadro and not akademik_:
        s.append("Kadrolar: " + ", ".join(kucuk(u) for u, _ in kadro.most_common(10)) + ".")
    if il:
        s.append(("İl: " if len(il) == 1 else "İller: ") + ", ".join(i for i, _ in il.most_common(12)) + ".")
    if kpss:
        s.append("İlanlarda istenen KPSS puan türleri: " + ve(sorted(kpss, key=lambda p: int(p[1:]))) + ".")
    return s


def aciklama(bas, ozet, liste, kelimeler, etiketler):
    """İlk satır akışta görünen tek satırdır, alım orada yazar. En çok beş etiket."""
    son = [OKU, "", NOT, "", " ".join(list(dict.fromkeys(etiketler))[:5])]
    orta = [*liste, *([""] + kelimeler if kelimeler else [])]
    m = [bas, "", CAGRI, "", ozet, *orta, "", *son]
    while len("\n".join(m)) > 2100 and orta:
        orta.pop()
        m = [bas, "", CAGRI, "", ozet, *orta, "", *son]
    return "\n".join(m)


# ---------- çizim

def ciz(yol, govde, css, hikaye=False):
    en, boy = 1080, 1920 if hikaye else 1350
    tarayici = next((p for p in map(shutil.which, ("google-chrome", "chromium", "chromium-browser")) if p), None)
    if not tarayici:
        sys.exit("Chrome bulunamadı")
    gecici = BURA / "_gecici"
    gecici.mkdir(exist_ok=True)
    try:
        s, p = gecici / "s.html", gecici / "s.png"
        s.write_text(f'<!doctype html><html lang=tr><meta charset=utf-8><link rel=stylesheet href=../turler.css><style>body{{height:{boy}px}}{css}</style>'
                     f'<body class={"hik" if hikaye else "gon"}>{govde}', encoding="utf-8")
        subprocess.run([tarayici, "--headless", "--no-sandbox", "--hide-scrollbars", "--force-device-scale-factor=1",
                        "--allow-file-access-from-files", f"--window-size={en},{boy}", f"--screenshot={p}", s.as_uri()],
                       check=True, capture_output=True, timeout=90)
        im = Image.open(p).convert("RGB")
        assert im.size == (en, boy), im.size
        im.save(yol, quality=93)
    finally:
        shutil.rmtree(gecici, ignore_errors=True)


def ayak(sag):
    return f"<footer><b>Kadro Takip</b><span>{sag}</span></footer>"


# ---------- kadro dökümü

def panel(p, olcek):
    """p: {ad, alt, satir: [[ad, sayı, ara yazı?]]}. Ara yazı yoksa yerinde çubuk olur."""
    f = len(p["satir"]) + 2.4 + (1 if p.get("alt") else 0)
    m = max(s[1] for s in p["satir"])
    o = "".join(
        f'<div class="b{" a" if len(s) > 2 else ""}"><span>{e(s[0])}</span><i>'
        + (e(s[2]) if len(s) > 2 else f'<u style="width:{max(2, 100 * s[1] / m):.1f}%"></u>') + f"</i><b>{binlik(s[1])}</b></div>"
        for s in p["satir"])
    return (f'<section style="flex:{f:.1f} 1 0"><h2><span>{e(p["ad"])}</span><b class=x>{binlik(sum(s[1] for s in p["satir"]))}</b></h2>'
            + (f'<p>{e(p["alt"])}</p>' if p.get("alt") else "") + o + "</section>")


def dokum_ciz(yol, d, hikaye):
    agir = lambda p: len(p["satir"]) + 2.4 + (1 if p.get("alt") else 0)
    top = sum(map(agir, d["panel"]))
    tek = top <= 19                                             # Az satır varsa tek sütun, büyük yazı.
    if tek:
        sutun = [d["panel"]]
    else:
        sutun = [[], []]
        for p in d["panel"]:                                    # Sırayı koruyarak dengeler.
            sutun[0 if sum(map(agir, sutun[0])) + agir(p) / 2 <= top / 2 or not sutun[0] else 1].append(p)
        if not sutun[1]:                                        # Tek uzun panel ikiye bölünür.
            p = d["panel"][0]; y = -(-len(p["satir"]) // 2)
            sutun = [[{**p, "satir": p["satir"][:y]}], [{**p, "ad": p["ad"] + ", devamı", "satir": p["satir"][y:]}]]
    yuk = max(sum(map(agir, s)) for s in sutun)
    alan = (1920 - 500 - 300 if hikaye else 1350 - 255 - 80) / yuk
    en_uzun = max(len(s[0]) for p in d["panel"] for s in p["satir"])
    sinir = (38 if tek else 24.5) if hikaye else (34 if tek else 22.5)
    if not tek and max(len(s) for p in d["panel"] for s in p["satir"]) > 2:    # Çubuk yoksa ada daha çok yer kalır.
        sinir += 3 if en_uzun < 27 else 1
    yazi = min(alan * .76, sinir)
    sol = f"{min(66, 20 + en_uzun * 1.2):.0f}%" if tek else ("258px" if hikaye else "240px")
    ust = f"{d['baslik'][0]}<br>{d['baslik'][1]}" if len(d["baslik"]) > 1 else e(d["baslik"][0])
    uzun = max(map(len, d["baslik"]))
    bas = (92 if hikaye else 78) * min(1, 15 / uzun)
    css = f"""body{{background:var(--k)}}.h{{color:#fff;padding:{'240px' if hikaye else '34px'} 44px 22px;display:flex;justify-content:space-between;align-items:flex-end;gap:30px}}
.h h1{{font-size:{bas:.0f}px}}.h p{{font-size:33px;font-weight:500;margin-top:12px;white-space:nowrap}}.say{{text-align:right}}.say .x{{font-size:{210 if hikaye else 180}px}}.say b{{font-size:30px;display:block;margin-top:14px}}
main{{display:grid;grid-template-columns:repeat({len(sutun)},minmax(0,1fr));gap:20px;padding:0 44px;flex:1;min-height:0}}main>div{{display:flex;flex-direction:column;gap:20px;min-height:0}}
section{{background:#fff;color:var(--s);padding:10px 20px 6px;display:flex;flex-direction:column}}h2{{display:flex;justify-content:space-between;align-items:baseline;font-size:{34 if not tek else 42}px;font-weight:800;border-bottom:5px solid var(--s);padding-bottom:6px;margin-bottom:4px}}h2 b{{font-size:{50 if not tek else 62}px;color:var(--k)}}
section p{{font-size:22px;color:var(--g);padding:4px 0 2px}}.b{{display:grid;grid-template-columns:{sol} minmax(0,1fr) {84 if not tek else 120}px;gap:6px;align-items:center;flex:1;font-size:{yazi:.1f}px;border-bottom:1px solid #e4dedb}}.b.a{{grid-template-columns:minmax(0,1fr) auto {58 if not tek else 96}px;gap:12px}}
.b:last-child{{border:0}}.b span{{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;line-height:1.25}}.b b{{text-align:right;font-weight:800}}.b i{{height:{yazi * .66:.0f}px}}.b.a i{{height:auto;font-style:normal;color:var(--g);font-size:.86em;white-space:nowrap}}.b u{{display:block;height:100%;background:var(--k)}}
.alt{{color:#fff;display:flex;justify-content:space-between;align-items:center;padding:18px 44px {'240px' if hikaye else '24px'};font-size:30px;font-weight:500}}.alt b{{font-weight:800}}"""
    ciz(yol, f'<div class=h><div><h1>{ust}</h1><p>{e(d["alt"])}</p></div><div class=say><div class=x>{binlik(d["toplam"])}</div><b>kişi</b></div></div>'
        + "<main>" + "".join("<div>" + "".join(panel(p, yazi) for p in s) + "</div>" for s in sutun) + "</main>"
        + f'<div class=alt><b>Kadro Takip</b><span>{d["ayak"]}</span></div>', css, hikaye)


def iki_satir(ad):
    """Başlığı iki dengeli satıra böler."""
    k = ad.split()
    if len(k) == 1:
        return [e(ad)]
    i = min(range(1, len(k)), key=lambda i: max(len(" ".join(k[:i])), len(" ".join(k[i:]))))
    return [e(" ".join(k[:i])), e(" ".join(k[i:]))]


def kurum_dokumu(ilanlar, gun, gosterilen):
    """Tek kurumun, unvanları ayrı ayrı bilinen en büyük açık alımı. Daha önce gösterilen seçilmez."""
    grup = collections.defaultdict(list)
    for x in ilanlar:
        k, son, _ = h.denetle(x, gun)
        if tur(x) != "akademik" and k and son:
            grup[kurum(x), son].append(x)
    aday = []
    for (ad, son), g in grup.items():
        no = f"kurum|{ad}|{son}"
        if no in gosterilen:
            continue
        duzeyler, sat = collections.defaultdict(collections.Counter), 0
        for x in g:
            for k in x["kadrolar"]:
                og = [s for s in k["sartlar"] if s["t"] == "ogrenim" and s.get("duzey")]
                dz = og[0]["duzey"] if len({s["duzey"] for s in og}) == 1 else None
                b = og[0].get("bolumler") or [] if len(og) == 1 else []
                u = cumle(k["unvan"])
                if u in ("Mühendis", "Tekniker", "Teknisyen") and b:    # "Mühendis" yerine bölümü.
                    u = cumle(re.sub(r" mühendisliği$", " mühendisi", b[0]) if u == "Mühendis" else f"{u}, {b[0]}")
                duzeyler[dz][u[:30]] += k["adet"]
        if None in duzeyler:
            tek = collections.Counter()
            for c in duzeyler.values():
                tek.update(c)
            duzeyler = {None: tek}
        sat = sum(map(len, duzeyler.values()))
        n = sum(sum(c.values()) for c in duzeyler.values())
        if 6 <= sat <= 52 and n >= 20:
            sira = [*reversed(h.DUZEY), None]
            pan = [dict(ad=cumle(h.DUZEY[z]) if z else "Kadrolar",
                        satir=[list(t) for t in duzeyler[z].most_common()]) for z in sira if z in duzeyler]
            tr = {"memur": "Memur ve sözleşmeli alımı", "belediye": "Belediye memurluğu", "isci": "İşçi alımı"}[tur(g[0])]
            aday.append((n, dict(kimlik=no, kurum=ad, baslik=iki_satir(ad), alt=tr, toplam=n, son=str(son), panel=pan,
                                 ayak=f"<b>Son başvuru {gun_ay(son)} {son.year}</b>",
                                 bas=f"{ad} {binlik(n)} kişi alıyor. Son başvuru {gun_ay(son)} {son.year}.",
                                 liste=[f"• {u}: {binlik(a)}" for p in pan for u, a in p["satir"][:8]], ilanlar=g)))
    return max(aday, key=lambda t: t[0])[1] if aday else None


def konu_dokumu(ilanlar, gun, gosterilen):
    """Büyük alım yoksa: belediyeler, kurumlar, üniversitelerin memur kadroları ya da yakında kapananlar."""
    acik = []
    for x in ilanlar:
        n, (_, son, _) = sayi(x), h.denetle(x, gun)
        if n and n <= h.EN_COK_KISI and son and son > gun and tur(x) != "akademik":    # Dev alımın kendi dökümü olur.
            acik.append((x, n, son))
    hafta = gun + dt.timedelta(days=7)

    def belediye_grubu(x):
        u = kucuk(unvanlar(x)[0])
        return "Zabıta memuru" if "zabıta" in u else "İtfaiye eri" if "itfaiye" in u else "Memur ve diğer"
    unv = lambda x: "Üniversitesi" in x["kurum"]
    konular = {
        "belediye": (["Belediye", "kadroları"], "Başvurusu açık olanlar", lambda x, s: tur(x) == "belediye", belediye_grubu),
        "kapanan": (["7 gün içinde", "kapananlar"], f"Son başvurusu {gun_ay(gun + dt.timedelta(days=1))}-{gun_ay(hafta)} olanlar",
                    lambda x, s: s <= hafta, lambda x: AD[tur(x)]),
        "kurum": (["Bakanlık ve", "kurumlar"], "Memur ve sözleşmeli, başvurusu açık",
                  lambda x, s: tur(x) == "memur" and not unv(x), lambda x: "Kadrolar"),
        "universite": (["Üniversitelerde", "personel alımı"], "Akademik dışı, başvurusu açık",
                       lambda x, s: tur(x) == "memur" and unv(x), lambda x: "Kadrolar"),
    }
    aday = []
    for no, (bas, alt, sec, grupla) in konular.items():
        once = tarih(gosterilen.get("konu|" + no)) or dt.date.min
        if once > gun - dt.timedelta(days=ARA_KONU):
            continue
        g = collections.defaultdict(collections.Counter)
        for x, n, son in acik:
            if sec(x, son):
                g[grupla(x)][kurum(x), son] += n
        duz = sorted(((n, p, k) for p, c in g.items() for k, n in c.items()), key=lambda t: -t[0])
        if len(duz) < 6:
            continue
        kesik = len(duz) > 40
        kal = {(p, k) for _, p, k in duz[:40]}
        kis = lambda ad: re.sub(r" (Belediyesi|Genel Müdürlüğü|Başkanlığı)$", "", uni(ad)).replace("Hazine ve Maliye Bakanlığı", "Hazine ve Maliye").replace("Cumhurbaşkanlığı ", "").replace("Devlet Hava Meydanları İşletmesi", "DHMİ").replace("Türkiye Şeker Fabrikaları A.Ş.", "Türkiye Şeker Fabrikaları").replace("Kültür ve Turizm Bakanlığı ", "")
        pan = [dict(ad=p, satir=[[kis(k[0]), n, gun_ay(k[1])] for k, n in c.most_common() if (p, k) in kal]) for p, c in g.items()]
        pan = sorted((p for p in pan if p["satir"]), key=lambda p: -len(p["satir"]))
        n = sum(s[1] for p in pan for s in p["satir"])
        aday.append((once, -n, dict(
            kimlik="konu|" + no, kurum=" ".join(bas), baslik=bas, alt=("En büyük 40 alım" if kesik else alt), toplam=n, panel=pan, ayak=OKU,
            bas=f"{' '.join(bas)}: {len(kal)} alımda {binlik(n)} kişi. {alt}.",
            liste=[f"• {k[0]}: {binlik(a)} kişi, son gün {gun_ay(k[1])}" for a, _, k in duz[:10]],
            ilanlar=[x for x, _, s in acik if sec(x, s)])))
    return min(aday, key=lambda t: t[:2])[2] if aday else None


def dokum(cikti, ilanlar, gun, durum):
    gos = durum.get("gosterilen", {})
    d = None
    for p in sorted((BURA / "dokum").glob("*.json")):
        v = json.loads(p.read_text(encoding="utf-8"))
        if v["kimlik"] not in gos and tarih(v["son"]) > gun:
            assert sum(s[1] for q in v["panel"] for s in q["satir"]) == v["toplam"], p.name
            d = v
            break
    d = d or kurum_dokumu(ilanlar, gun, gos) or konu_dokumu(ilanlar, gun, gos)
    if not d:
        return None
    dokum_ciz(cikti / "01.jpg", d, False)
    dokum_ciz(cikti / "hikaye.jpg", d, True)
    iz = f"{gun_ay(gun)} {gun.year} kadro dökümü"
    bas, _, kalan = d.get("metin", "").partition("\n\n")           # Elle hazırlanmış dökümün metni hazırdır.
    etk = ["#kpss", "#memuralımı", "#personelalımı"] + ([etiket(d["kurum"])] if not d["kimlik"].startswith("konu|") else []) + ["#kamupersonelalımı"]
    return (aciklama(d.get("bas") or bas, iz + ":", d.get("liste") or kalan.split("\n"), aranan(d.get("ilanlar", [])), etk),
            {d["kimlik"]: str(gun)}, f"{d['kurum']}, {d['toplam']} kişi", iz)


# ---------- akademik

def akademik_sec(ilanlar, gun, gosterilen):
    """Bugün yayımlananlar yeterliyse onlar, değilse son günü en yakın olup henüz gösterilmeyenler."""
    s = [x for x in ilanlar if tur(x) == "akademik"]
    acik = lambda g: [t for t in topla(g, gun) if t[0] and t[0] > gun and t[2]["n"]]
    no = lambda t: f"ak|{t[1]}|{t[0]}"
    yeni = [t for t in acik([x for x in s if x.get("yayin") == str(gun)]) if no(t) not in gosterilen]
    if len(yeni) >= 8:
        if len(yeni) > EN_COK_SATIR:
            yeni = sorted(sorted(yeni, key=lambda t: -t[2]["n"])[:EN_COK_SATIR], key=lambda t: (t[0], -t[2]["n"]))
            return yeni, "Bugün yayımlanan en büyük alımlar", no
        return yeni, "Bugün yayımlanan ilanlar", no
    hepsi = acik(s)
    kalan = [t for t in hepsi if no(t) not in gosterilen]
    if len(kalan) < 6:
        kalan = [t for t in hepsi if t[0] <= gun + dt.timedelta(days=7)]
    kalan = kalan[:EN_COK_SATIR]
    if len(kalan) == EN_COK_SATIR:          # Yarım kalan son günü çıkar, o günün tamamı sonraki gönderide olsun.
        tam = [t for t in kalan if t[0] != kalan[-1][0]]
        if len(tam) >= 12:
            kalan = tam
    return kalan, "Son başvurusu yaklaşanlar", no


def akademik_ciz(yol, satirlar, alt, hikaye):
    gr = collections.OrderedDict()
    for s, k, v in satirlar:
        gr.setdefault(s, []).append((k, v))
    n, tam = toplam(satirlar)
    u = len({k for _, k, _ in satirlar})

    def dagilim(v):
        if "?" in v["c"]:
            return v["u"][0] if len(v["u"]) == 1 and len(v["u"][0]) < 32 else "Öğretim elemanı"
        c = [(KISA[a].replace(" Üyesi", ""), v["c"][a]) for a in KISA if v["c"][a]]
        if len(c) > 4:
            c = c[:3] + [("diğer", sum(m for _, m in c[3:]))]
        return ", ".join(f"{a} {m}" for a, m in c)
    govde = "".join(
        f'<div class=gr style="flex:{len(g)}"><div class=d><div class=x>{s.day}</div><b>{h.AYLAR[s.month - 1]}</b></div><div class=t>' + "".join(
            f"<div class=a><em>{e(uni(k))}</em><span>{e(dagilim(v))}</span><b>{adet(v)}</b></div>" for k, v in g)
        + "</div></div>" for s, g in gr.items())
    bos = 1920 - 480 - 330 if hikaye else 1350 - 275 - 100
    r = 84
    while r > 24 and sum(max(len(g) * r, 76) + 20 for g in gr.values()) > bos:     # Tek satırlık gün de yaprak kadar yer tutar.
        r -= .5
    k = min(1.35, r / (50 if hikaye else 38)) if r > (50 if hikaye else 38) else 1
    css = f""".h{{background:var(--k);color:#fff;padding:{'240px' if hikaye else '44px'} 56px 34px;display:flex;justify-content:space-between;align-items:flex-end}}.h h1{{font-size:{92 if hikaye else 80}px}}.h p{{font-size:33px;font-weight:500;margin-top:16px}}.say{{text-align:right}}.say .x{{font-size:{230 if hikaye else 200}px}}.say b{{display:block;font-size:32px;margin-top:14px}}
main{{flex:1;display:flex;flex-direction:column;justify-content:space-evenly;padding:0 56px;min-height:0}}.gr{{flex:none!important;display:flex;gap:26px;border-top:4px solid var(--s);padding:8px 0}}.gr:first-child{{border:0}}.d{{width:140px;flex:none;display:flex;align-items:flex-end;gap:8px;align-self:flex-start}}.d .x{{font-size:84px;color:var(--k);padding-top:6px}}.d b{{font-size:22px}}.t{{flex:1;min-width:0}}
.a{{display:grid;grid-template-columns:375px minmax(0,1fr) auto;gap:12px;align-items:center;height:{min(r, 50 if hikaye else 38) * k:.1f}px;border-bottom:1px solid #d9d2ce;font-size:{(30 if hikaye else 28) * min(k, 1.12):.0f}px}}.a:last-child{{border:0}}.a em{{font-style:normal;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;line-height:1.25}}.a span{{font-size:{24 if hikaye else 22}px;color:var(--g);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}.a b{{text-align:right;font-weight:800;color:var(--k);font-size:{32 if hikaye else 30}px}}"""
    ciz(yol, f'<div class=h><div><h1>Akademik<br>kadrolar</h1><p>{alt}</p></div><div class=say><div class=x>{binlik(n)}</div><b>{"" if tam else "en az, "}kişi, {u} üniversite</b></div></div>'
        f"<main>{govde}</main>" + ayak(OKU), css, hikaye)


def akademik(cikti, ilanlar, gun, durum):
    sat, alt, no = akademik_sec(ilanlar, gun, durum.get("gosterilen", {}))
    if len(sat) < 3:
        return None
    for hikaye, ad in ((False, "01.jpg"), (True, "hikaye.jpg")):
        akademik_ciz(cikti / ad, sat, alt, hikaye)
    u = len({k for _, k, _ in sat})
    sirali = sorted(sat, key=lambda t: -t[2]["n"])
    iz = f"{gun_ay(gun)} {gun.year} akademik kadrolar"
    uzun = {"Profesör": "profesör", "Doçent": "doçent", "Doktor Öğretim Üyesi": "doktor öğretim üyesi",
            "Araştırma Görevlisi": "araştırma görevlisi", "Öğretim Görevlisi": "öğretim görevlisi"}
    var = [b for a, b in uzun.items() if any(v["c"][a] for *_, v in sat)]
    m = aciklama(f"{u} üniversitede {kisi(sat)} için akademik kadro. {alt}.", iz + ":",
                 [f"• {k}: {adet(v)} kişi, son gün {gun_ay(s)}" for s, k, v in sirali[:12]],
                 ["Kadrolar: " + ", ".join(var) + "."] if var else [],
                 ["#akademikkadro", "#öğretimüyesi", "#araştırmagörevlisi", "#öğretimgörevlisi", "#akademikilan"])
    return m, {no(t): str(gun) for t in sat}, f"{u} üniversite, {kisi(sat)}", iz


# ---------- günün bütün ilanları

LISTE_CSS = """.h{background:var(--k);color:#fff;padding:40px 56px 30px}.h h1{font-size:72px}.h p{font-size:32px;font-weight:500;margin-top:10px}table{border-collapse:collapse;margin:0 56px;width:968px;table-layout:fixed}th{text-align:left;font-size:25px;color:var(--g);height:54px;border-bottom:5px solid var(--s)}
td{border-bottom:2px solid #d9d2ce;font-size:27px;line-height:1.05;vertical-align:middle;padding-right:16px}td:first-child{font-weight:800;font-size:29px}td.t{font-weight:700;white-space:nowrap;padding:0}.n{text-align:right;padding:0;color:var(--k);font-size:54px}td.n.y{font-family:S;font-size:25px;font-weight:500;color:var(--g)}th.n{font-size:25px;color:var(--g)}tr:last-child td{border:0}
.akademik .c2{-webkit-line-clamp:1!important}.akademik td{font-size:25px}.akademik td:first-child{font-size:28px}td.n.x{font-size:52px}.akademik td.n.x{font-size:44px}.c2{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;line-height:1.15}.kutu{flex:1;min-height:0}"""
KAPAK_CSS = """.kp{background:var(--k);color:#fff;padding:60px 56px 46px;display:flex;gap:40px;align-items:flex-end}.kp .x{font-size:440px}.kp h1{font-size:64px}.kp p{font-size:36px;font-weight:500;margin-top:18px;line-height:1.25}.li{flex:1;display:flex;flex-direction:column;margin:0 56px}.q{flex:1;display:flex;justify-content:space-between;align-items:center;border-bottom:4px solid var(--s)}.q:last-child{border:0}.q b{font-size:54px;font-weight:800;display:block}.q span{font-size:32px;color:var(--g)}.q .x{font-size:140px}.q small{font-family:S;font-size:34px;font-weight:500;color:var(--g);margin-right:16px}.hik .kp{padding-top:260px}"""
SON_CSS = ".so{flex:1;background:var(--k);color:#fff;padding:0 56px;display:flex;flex-direction:column;justify-content:center}.so h1{font-size:112px}.so p{font-size:50px;margin-top:32px;line-height:1.3;font-weight:500}.nt{padding:46px 56px;font-size:36px;line-height:1.35;color:var(--g)}.nt b{color:var(--s)}"


def satir_tablosu(t, satirlar, satir_boyu=None):
    o = ""
    for s, k, v in satirlar:
        u = ", ".join([v["u"][0]] + [kucuk(a) for a in v["u"][1:2]]) + (f' ve {len(v["u"]) - 2} kadro daha' if len(v["u"]) > 2 else "")
        if t == "akademik":
            k, ks = uni(k), {cumle(a): b for a, b in KISA.items()}
            w = [ks.get(a) or (a.replace("Öğretim üyesi ve öğretim görevlisi", "Öğr. üyesi, Öğr. Gör.").replace("Öğretim üyesi", "Öğr. üyesi")
                 .replace("Öğretim elemanı", "Öğr. elemanı").replace("Ders veren öğretim görevlisi", "Öğr. Gör.")) for a in v["u"]]
            w = list(dict.fromkeys(w))
            u = ", ".join(w[:2]) + (f" +{len(w) - 2}" if len(w) > 2 else "")
        buyuk = v["n"] and v["tam"]
        o += (f"<tr><td><div class=c2>{e(k)}</div><td><div class=c2>{e(u)}</div><td class=t>{gun_ay(s) if s else 'ilanda'}"
              f'<td class="n {"x" if buyuk else "y"}">{adet(v)}')
    b = satir_boyu or (50 if t == "akademik" else 86)
    return (f'<table class={t} style="height:{min(1040, 56 + len(satirlar) * b)}px"><colgroup><col style="width:{410 if t == "akademik" else 400}px"><col>'
            f'<col style="width:130px"><col style="width:110px"></colgroup><tr><th>{"Üniversite" if t == "akademik" else "Kurum"}<th>Kadro<th>Son gün<th class=n>Kişi</tr>{o}</table>')


def one_cikan(hepsi):
    """Kapağa yazılacak alım: (son gün, kurum, satır, akademik mi). Sayısı ve son günü kesin olanların en büyüğü;
    akademik olmayan 20 kişilik bir alım varsa daha çok kişiyi ilgilendirdiği için o öne geçer."""
    ak = lambda v: all(AKADEMIK.search(kucuk(u)) for u in v["u"])
    a = sorted(((s, k, v, ak(v)) for s, k, v in hepsi if s and v["tam"] and v["n"] >= 2), key=lambda t: -t[2]["n"])
    return next((t for t in a if not t[3] and t[2]["n"] >= 20), a[0] if a else None)


def one_cikan_kapak(one, hepsi, gun, kurum_s):
    s, k, v, ak = one
    ad = sade(k)
    ad = ad if len(ad) <= 60 else ad[:59].rsplit(" ", 1)[0] + "…"
    ne = "akademik personel alıyor" if ak else "kişi alıyor"
    u = v["u"]                                  # Genel adlı bir kadro da varsa unvan yazılmaz, hepsi o unvandan sanılmasın.
    alt = " ve ".join([u[0]] + [kucuk(a) for a in u[1:]]) if len(u) <= 2 and not ak and not GENEL & set(u) else ""
    digerleri = sorted((t for t in hepsi if t[2] is not v and t[2]["n"] and t[2]["tam"]), key=lambda t: -t[2]["n"])[:3]
    boy = 104 if len(ad) <= 22 else 84 if len(ad) <= 34 else 70
    n = binlik(v["n"])
    css = f""".on{{flex:1;background:var(--k);color:#fff;padding:54px 56px 44px;display:flex;flex-direction:column}}.on .t{{font-size:34px;font-weight:700}}.on h1{{font-size:{boy}px;margin-top:auto}}.on .x{{font-size:{min(460, 1500 // len(n))}px;margin-top:44px}}.on .k{{font-size:76px;font-weight:800;margin-top:30px;line-height:1}}.on p{{font-size:40px;font-weight:500;margin-top:20px;line-height:1.2}}
.dg{{padding:26px 56px 14px}}.dg h2{{font-size:32px;font-weight:800;margin-bottom:8px}}.dg div{{display:flex;justify-content:space-between;align-items:center;gap:20px;border-top:2px solid #d9d2ce;font-size:33px;height:62px}}.dg span{{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;line-height:1.25}}.dg b{{font-size:38px;font-weight:800;color:var(--k)}}"""
    d = "".join(f"<div><span>{e(q)}</span><b>{binlik(w['n'])}</b></div>" for _, q, w in digerleri)
    return (f"<div class=on><div class=t>{gun_ay(gun)} {gun.year}, yeni ilanlar</div><h1>{e(ad)}</h1><div class=x>{n}</div><div class=k>{ne}</div>"
            f"<p>{e(alt) + '<br>' if alt else ''}Son başvuru {gun_ay(s)}</p></div>"
            + (f"<div class=dg><h2>Bugün {kurum_s} kurumun ilanı var</h2>{d}</div>" if d else "") + ayak("Kaydır"), css)


def gunluk_sayfalar(ilanlar, gun):
    """(gönderi sayfaları, hikâye), her biri (gövde, css)."""
    T = {t: topla([x for x in ilanlar if tur(x) == t], gun) for t in AD}
    T = {t: s for t, s in T.items() if s}
    hepsi = sorted((s for g in T.values() for s in g), key=lambda t: (t[0] or dt.date.max, -t[2]["n"]))
    kurum_s = len({k for _, k, _ in hepsi})
    az = len(hepsi) <= 10                       # Az ilan varsa tür tür bölünmez, tek tabloda durur.
    S = []
    if az:
        S.append(("Günün ilanları", f"{kurum_s} kurum, {kisi(hepsi)}", "karisik", hepsi))
    for t, satirlar in ({} if az else T).items():
        b = 20 if t == "akademik" else 12
        m = -(-len(satirlar) // b)
        if t == "isci" and "belediye" in T and len(T["belediye"]) + len(satirlar) <= 10:
            S[-1] = ("Belediye ve işçi", f"Belediye memurluğu {kisi(T['belediye'])}, işçi {kisi(satirlar)}", "karisik", T["belediye"] + satirlar)
            continue
        for i in range(m):
            S.append((AD[t], kisi(satirlar) + (f", {i + 1}. bölüm" if m > 1 else ""), t, satirlar[i * len(satirlar) // m:(i + 1) * len(satirlar) // m]))
    eksik = sum(len(s[3]) for s in S[8:])       # Kapak ve kapanışla en çok 10 görsel.
    S = S[:8]
    n = len(S) + 2

    def kapak(sag, hikaye):
        b = f'<div class=kp><div class=x>{gun.day}</div><div><h1>{h.AYLAR[gun.month - 1]} {h.GUNLER[gun.weekday()]}</h1><p>Listeye bugün eklenen ilanlar:<br>{kurum_s} kurum, {kisi(hepsi)}</p></div></div>'
        if hikaye and az:
            return b + f"<div style='flex:1;padding-top:30px'>{satir_tablosu('karisik', hepsi, 100)}</div>" + ayak(sag), LISTE_CSS + KAPAK_CSS
        o = ""
        for t, s in T.items():
            m, tam = toplam(s)
            sol = f"{len({k for _, k, _ in s})} kurum"
            o += f'<div class=q><div><b>{AD[t]}</b><span>{sol}</span></div>' + (
                f'<div class=x>{"" if tam else "<small>en az</small>"}{binlik(m)}</div>' if m else "<span>kişi sayısı ilanlarda</span>") + "</div>"
        return b + f"<div class=li>{o}</div>" + ayak(sag), KAPAK_CSS
    one = one_cikan(hepsi)
    sayfalar = [one_cikan_kapak(one, hepsi, gun, kurum_s) if one else kapak("Kaydır", False)]
    for i, (ad, alt, t, satirlar) in enumerate(S, 2):
        sayfalar.append((f"<div class=h><h1>{ad}</h1><p>{alt}</p></div><div class=kutu>{satir_tablosu(t, satirlar)}</div>" + ayak(f"{i}/{n}"), LISTE_CSS))
    ek = f"Yer kalmadığı için {eksik} satır burada yok. " if eksik else ""
    sayfalar.append(("<div class=so><h1>Son günü kaçırma</h1><p>Yeni kadrolar için takip et, sana uyan ilanı kaydet.</p></div>"
                     f"<div class=nt><b>{OKU}</b><br>{ek}{NOT}</div>" + ayak(f"{n}/{n}"), SON_CSS))
    return sayfalar, kapak("Tamamı bugünkü gönderide.", True), hepsi


def gunluk(cikti, ilanlar, gun, durum, ham):
    gorulen = durum["gorulen"]
    yeni = h.yeni_ilanlar(h.ayikla_iki_kaynak(ham, gorulen), gorulen, gun)
    if not yeni:
        return None
    # Çoğu ilan sorunluysa hata büyük olasılıkla kaynakta ya da okuyucudadır.
    sorun = [x["kurum"] for x in yeni if h.denetle(x, gun)[2]]
    if len(yeni) >= 4 and len(sorun) > len(yeni) / 2:
        raise ValueError(f"{len(yeni)} yeni ilanın {len(sorun)} tanesi şüpheli")
    sayfalar, hikaye, hepsi = gunluk_sayfalar(ayikla_alt(yeni), gun)
    for i, (g, css) in enumerate(sayfalar, 1):
        ciz(cikti / f"{i:02}.jpg", g, css)
    ciz(cikti / "hikaye.jpg", *hikaye, True)
    ks = {}
    for s, k, v in hepsi:
        ks.setdefault(k, []).append((s, k, v))
    sira = sorted(ks.items(), key=lambda t: -toplam(t[1])[0])
    one = one_cikan(hepsi)
    iz = f"{gun_ay(gun)} {gun.year}: listeye yeni eklenen kadrolar"
    liste = []
    for k, g in sira[:10]:
        sonlar = {s for s, *_ in g}
        liste.append(f"• {k}: {kisi(g).replace('ilanlarda', 'ilanda')}. " + (f"Son başvuru {gun_ay(next(iter(sonlar)))}" if len(sonlar) == 1 and None not in sonlar else "Son günler ilanlarda"))
    if len(sira) > 10:
        liste.append(f"• {len(sira) - 10} kurum daha")
    bas = f"{sade(one[1])} {binlik(one[2]['n'])} {'akademik personel' if one[3] else 'kişi'} alıyor. Son başvuru {gun_ay(one[0])}." if one else f"Bugün {len(ks)} kurumun ilanı eklendi."
    m = aciklama(bas, f"{iz}. {len(ks)} kurum, {kisi(hepsi)}.", liste, aranan(yeni),
                 ["#kpss", "#memuralımı", "#personelalımı"] + ([etiket(one[1])] if one else []) + ["#işilanları"])
    return m, {}, f"{len(ks)} kurum, {kisi(hepsi)}", iz


# ---------- akış

def turler_durumu(durum):
    """Eski durum dosyasında yalnızca son_paylasim vardır; o, günlük gönderidir."""
    t = durum.setdefault("turler", {})
    if "gunluk" not in t:
        t["gunluk"] = {"gonderi": durum.get("son_paylasim")}
    return t


def main():
    a = argparse.ArgumentParser()
    a.add_argument("liste"); a.add_argument("durum"); a.add_argument("cikti"); a.add_argument("--simdi")
    a = a.parse_args()
    simdi = dt.datetime.fromisoformat(a.simdi) if a.simdi else dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).replace(tzinfo=None)
    gun = simdi.date()
    cikti = pathlib.Path(a.cikti); cikti.mkdir(parents=True, exist_ok=True)
    veri = json.loads(pathlib.Path(a.liste).read_text(encoding="utf-8"))
    durum = json.loads(pathlib.Path(a.durum).read_text(encoding="utf-8"))
    ham = veri.get("toplu", []) + veri["ilanlar"]
    rapor, hazir, hata = [], [], False
    if veri["alinma"] != str(gun):
        rapor.append(f"Liste bugünün değil: {veri['alinma']}")
    else:
        t = turler_durumu(durum)
        ilanlar = ayikla_alt(h.ayikla_iki_kaynak(ham, {}))
        for ad, saat in SAAT.items():
            yapilan = t.get(ad, {})
            if yapilan.get("gonderi") == yapilan.get("hikaye") == str(gun):
                rapor.append(f"{ad}: bugün paylaşıldı"); continue
            if simdi + ERKEN < dt.datetime.combine(gun, dt.time(*saat)):
                rapor.append(f"{ad}: saati gelmedi"); continue
            k = cikti / ad
            shutil.rmtree(k, ignore_errors=True); k.mkdir()
            elle = BURA / "hazir" / str(gun) / ad
            try:
                if elle.is_dir():
                    for p in elle.iterdir():
                        shutil.copy(p, k / p.name)
                    s = json.loads((elle / "ek.json").read_text(encoding="utf-8")) if (elle / "ek.json").exists() else {}
                    s = (None, s, "elle hazırlandı", None)
                elif yapilan.get("gonderi") == str(gun):
                    # Gönderi çıktı, hikâye çıkmadı: görsel dalındaki hazır hikâye kullanılır, yoksa bırakılır.
                    rapor.append(f"{ad}: yalnızca hikâye kaldı"); k.rmdir()
                    hazir.append(ad); continue
                else:
                    s = gunluk(k, ilanlar, gun, durum, ham) if ad == "gunluk" else {"dokum": dokum, "akademik": akademik}[ad](k, ilanlar, gun, durum)
            except Exception as x:      # Bir türün hatası ötekileri durdurmaz.
                hata = True
                rapor.append(f"{ad}: HATA {type(x).__name__}: {x}"); shutil.rmtree(k, ignore_errors=True); continue
            if s is None:
                rapor.append(f"{ad}: uygun ilan yok"); k.rmdir(); continue
            metin, gosterilen, ozet, iz = s
            if metin:
                (k / "metin.txt").write_text(metin[:2200], encoding="utf-8")
            ek = {"gun": str(gun), "saat": "%02d:%02d" % saat, "gosterilen": gosterilen, "iz": iz}
            if ad == "gunluk":
                esik = str(gun - dt.timedelta(days=h.UNUTMA_GUNU))
                ek["gorulen"] = {a: b for a, b in durum["gorulen"].items() if b >= esik} | {a: str(gun) for x in ham for a in h.anahtarlar(x)}
            (k / "sonuc.json").write_text(json.dumps(ek, ensure_ascii=False, indent=0), encoding="utf-8")
            hazir.append(ad); rapor.append(f"{ad}: hazır, {ozet}")
    (cikti / "ozet.json").write_text(json.dumps({"gun": str(gun), "hazir": hazir, "rapor": rapor, "hata": hata}, ensure_ascii=False), encoding="utf-8")
    print("\n".join(rapor))


if __name__ == "__main__":
    main()
