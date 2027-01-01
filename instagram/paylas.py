"""Hazırlanan türleri Instagram'da gönderi ve hikâye olarak paylaşır.

Kullanım: paylas.py gun_klasoru gorsel_adresi durum.json tür [tür ...]
Her paylaşımdan sonra durum.json hemen yazılır; yeniden çalışınca yapılmış olan atlanır.
INSTAGRAM_TOKEN ortam değişkeninden okunur ve hiçbir yere yazdırılmaz.
"""
import datetime as dt, json, os, pathlib, sys, time, urllib.error, urllib.parse, urllib.request

API = os.environ.get("INSTAGRAM_API", "https://graph.facebook.com/v25.0")
UTC3 = dt.timezone(dt.timedelta(hours=3))


class Hata(Exception):
    pass


def istek(yol, veri=None, **sorgu):
    adres = f"{API}/{yol}" + ("?" + urllib.parse.urlencode(sorgu) if sorgu else "")
    r = urllib.request.Request(adres, data=urllib.parse.urlencode(veri).encode() if veri else None,
                               headers={"Authorization": "Bearer " + os.environ["INSTAGRAM_TOKEN"]})
    try:
        with urllib.request.urlopen(r, timeout=60) as c:
            return json.load(c)
    except urllib.error.HTTPError as h:
        raise Hata(f"Instagram {yol} isteğini reddetti ({h.code}): {h.read().decode(errors='replace')[:600]}") from None
    except (OSError, ValueError) as x:
        raise Hata(f"Instagram {yol} isteğine ulaşılamadı: {type(x).__name__}") from None


def hesap():
    if os.environ.get("INSTAGRAM_ID"):
        return os.environ["INSTAGRAM_ID"]
    d = istek("me/assigned_instagram_accounts", fields="id,username").get("data", [])
    if len(d) != 1:
        raise Hata(f"Anahtar {len(d)} Instagram hesabı görüyor, tam bir hesap bekleniyordu. INSTAGRAM_ID değişkenini ayarla.")
    print("Hesap:", d[0].get("username"))
    return d[0]["id"]


def bekle(kap):
    for _ in range(30):
        d = istek(kap, fields="status_code").get("status_code")
        if d in ("FINISHED", "PUBLISHED"):
            return
        if d in ("ERROR", "EXPIRED"):
            raise Hata(f"Instagram görseli işleyemedi: {d}")
        time.sleep(float(os.environ.get("BEKLEME", 10)))
    raise Hata("Instagram görselleri beş dakikada işlemedi")


def yayinla(ig, veri):
    kap = istek(f"{ig}/media", veri)["id"]
    bekle(kap)
    try:
        return istek(f"{ig}/media_publish", {"creation_id": kap})["id"]
    except Hata:
        # Yanıt yolda kaybolmuş olabilir; yayımlandıysa yeniden denenmesin.
        time.sleep(float(os.environ.get("BEKLEME", 10)))
        if istek(kap, fields="status_code").get("status_code") == "PUBLISHED":
            return kap
        raise


def zaman(s):
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z")


def gonderi(ig, klasor, adres, iz):
    """Paylaşır. Durum kaydı önceki çalışmada yazılamadıysa hesaptaki aynı gönderiyi bulur ve onu döndürür."""
    metin = (klasor / "metin.txt").read_text(encoding="utf-8")
    son = istek(f"{ig}/media", fields="caption,permalink,timestamp", limit=15).get("data", [])
    iz = iz or metin.split(":")[0]          # "2 Ocak 2027 kadro dökümü" gibi: o günün o türüne özgü söz.
    ayni = next((m for m in son if iz in (m.get("caption") or "")), None)
    if ayni:
        print("Gönderi hesapta zaten var:", ayni.get("permalink"))
        return ayni
    resim = sorted(p.name for p in klasor.glob("[0-9]*.jpg"))
    if len(resim) == 1:
        no = yayinla(ig, {"image_url": f"{adres}/{resim[0]}", "caption": metin})
    else:
        cocuk = [istek(f"{ig}/media", {"image_url": f"{adres}/{p}", "is_carousel_item": "true"})["id"] for p in resim]
        for c in cocuk:
            bekle(c)
        no = yayinla(ig, {"media_type": "CAROUSEL", "children": ",".join(cocuk), "caption": metin})
    print("Gönderi paylaşıldı:", no)
    return None


def hikaye(ig, adres, onceki):
    """onceki: durum kaydı kaybolmuş gönderi. Onun ardından çıkmış bir hikâye varsa o da çıkmış sayılır."""
    if onceki and onceki.get("timestamp"):
        t = zaman(onceki["timestamp"])
        for m in istek(f"{ig}/stories", fields="timestamp").get("data", []):
            if dt.timedelta(0) <= zaman(m["timestamp"]) - t < dt.timedelta(minutes=15):
                print("Hikâye hesapta zaten var")
                return
    print("Hikâye paylaşıldı:", yayinla(ig, {"media_type": "STORIES", "image_url": f"{adres}/hikaye.jpg"}))


def main():
    gunluk, adres, yol = pathlib.Path(sys.argv[1]), sys.argv[2].rstrip("/"), pathlib.Path(sys.argv[3])
    hatalar, ig = [], None
    for tur in sys.argv[4:]:
        klasor = gunluk / tur
        durum = json.loads(yol.read_text(encoding="utf-8"))
        turler = durum.setdefault("turler", {})
        if "gunluk" not in turler:
            turler["gunluk"] = {"gonderi": durum.get("son_paylasim")}
        t = turler.setdefault(tur, {})

        def yaz():
            yol.write_text(json.dumps(durum, ensure_ascii=False, indent=0), encoding="utf-8")
        try:
            if not (klasor / "sonuc.json").exists():
                raise Hata("hazırlanmış görsel yok")
            ek = json.loads((klasor / "sonuc.json").read_text(encoding="utf-8"))
            simdi = dt.datetime.now(UTC3)
            saat = dt.datetime.combine(simdi.date(), dt.time.fromisoformat(ek["saat"]), UTC3)
            if ek["gun"] == str(simdi.date()) and simdi < saat:
                sure = (saat - simdi).total_seconds()
                print(f"{tur}: saat {ek['saat']} bekleniyor"); sys.stdout.flush()
                time.sleep(min(sure, 3000) * float(os.environ.get("SAAT_CARPANI", 1)))
            if ek["gun"] != str(dt.datetime.now(UTC3).date()):
                raise Hata(f"hazırlık {ek['gun']} gününe ait, paylaşılmadı")
            ig = ig or hesap()
            onceki = None
            if t.get("gonderi") != ek["gun"]:
                onceki = gonderi(ig, klasor, adres + "/" + tur, ek.get("iz"))
                t["gonderi"] = ek["gun"]
                esik = str(dt.date.fromisoformat(ek["gun"]) - dt.timedelta(days=90))
                durum["gosterilen"] = {k: v for k, v in durum.get("gosterilen", {}).items() if v >= esik} | (ek.get("gosterilen") or {})
                if tur == "gunluk":
                    durum["son_paylasim"], durum["gorulen"] = ek["gun"], ek["gorulen"]
                yaz()
            if t.get("hikaye") != ek["gun"] and (klasor / "hikaye.jpg").exists():
                hikaye(ig, adres + "/" + tur, onceki)
                t["hikaye"] = ek["gun"]
                yaz()
        except Hata as x:           # Bir türün hatası ötekileri durdurmaz; sonraki çalışma yeniden dener.
            hatalar.append(f"{tur}: {x}")
            print("::error::" + hatalar[-1])
    if hatalar:
        sys.exit(1)


if __name__ == "__main__":
    main()
