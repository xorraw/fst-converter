"""สะพานระหว่างหน้าเว็บกับตัวแปลง: รับ/คืนเป็น JSON และไฟล์ใน memory ของเบราว์เซอร์เท่านั้น"""
import io
import json
import os
import zipfile

import fstcore as fc
import plugins

WORK = "/tmp/fst"
files = {}          # id -> {"name", "data", "info", "slots"}
complete = False    # มีรายชื่อครบพอจะบอกว่าไม่เจอ
installed = None    # รายชื่อปลั๊กอินในเครื่องผู้ใช้ (None = ยังไม่ได้เช็ก)


def _tr(lang):
    return (lambda th, en: en) if lang == "en" else (lambda th, en: th)


def versions():
    return json.dumps([{"id": v.version, "label": v.label} for v in fc.FL_VERSIONS])


def add(fid, name, data, lang="th"):
    os.makedirs(WORK, exist_ok=True)
    path = f"{WORK}/{fid}{os.path.splitext(name)[1].lower()}"
    data = bytes(data)
    with open(path, "wb") as fh:
        fh.write(data)
    try:
        info = fc.inspect(path)
        if not info.ok:
            return json.dumps({"ok": False, "error": plugins.explain(info.error, _tr(lang))})
        slots = plugins.inspect_file(path, info)
    except Exception as e:  # ไฟล์แปลกๆ ต้องไม่ทำให้ทั้งหน้าพัง
        return json.dumps({"ok": False, "error": plugins.explain(e, _tr(lang))})
    finally:
        os.remove(path)
    files[fid] = {"name": name, "data": data, "slots": slots}
    return json.dumps({"ok": True, "version": info.version, "fl": info.fl_name, "mismatch": info.mismatch,
                       "project": name.lower().endswith(".flp")})


def remove(fid):
    files.pop(fid, None)


def plugin_list(fid):
    out = []
    for j, p in sorted(files[fid]["slots"].items()):
        if installed is not None:
            state = plugins.status(p, installed, complete)
        else:
            state = "Stock" if p[3] else ""
        out.append({"slot": j + 1, "name": p[1], "vendor": p[0], "state": state})
    return json.dumps(out)


def read_nfo(text):
    """ไฟล์ .nfo ของ FL (Plugin database/Installed) -> ชื่อที่ใช้เทียบ เก็บแค่ชื่อไฟล์ ไม่เก็บ path"""
    keys = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    found = set()
    for i in range(int(keys.get("ps_files", "1") or 1) if keys.get("ps_files", "1").isdigit() else 1):
        full = keys.get(f"ps_file_filename_{i}", "")
        if not full or full.startswith("%FLPath%"):   # มากับ FL รู้อยู่แล้ว
            continue
        found.add(full.replace("\\", "/").rsplit("/", 1)[-1].lower())
        guid = keys.get(f"ps_file_guid_{i}", "").strip("{}").replace("-", "")
        if "waveshell" in full.lower() and guid[:6].upper() == "565354":
            # Waves ทุกตัวใช้ WaveShell ไฟล์เดียวกัน รหัส 4 ตัวหลังคำว่า VST ใน guid คือปลั๊กอินตัวไหน
            try:
                found.add("waves:" + bytes.fromhex(guid[6:14]).decode("ascii"))
            except ValueError:
                found.add("waves:?")
    return found


def read_list(texts_json):
    """ไฟล์ .nfo ทั้งหมด -> ชื่อที่ใช้เทียบ"""
    found = set()
    for text in json.loads(texts_json):
        found |= read_nfo(text)
    return json.dumps(sorted(found))


def set_installed(names_json, sure):
    """sure = มีรายชื่อจาก FL ครบแล้ว จึงบอกว่า ไม่เจอ ได้ ถ้ามีแค่บางโฟลเดอร์จะเป็น ไม่แน่ใจ"""
    global installed, complete
    installed, complete = set(json.loads(names_json)) or None, bool(sure)


def target_of(version, own="", build=""):
    return plugins.custom_target(own, build) if version == "custom" else fc.find_version(version)


def custom_info(own, build, lang="th"):
    """เวอร์ชั่นที่จะได้จากเลขที่พิมพ์เอง (null = เลขใช้ไม่ได้)"""
    t = plugins.custom_target(own, build)
    if not t:
        return "null"
    p, tr = t.version.split("."), _tr(lang)
    return json.dumps({"version": t.version, "text": " • ".join((fc.marketing_name(t.version), tr("เวอร์ชั่น ", "version ") + ".".join(p[:3]),
                                                               "build " + p[3] if len(p) > 3 else tr("ไม่มี build", "no build")))})


def convert(ids_json, version, lang="th", own="", build=""):
    """แปลงทุกไฟล์ คืน (สรุป JSON, ชื่อไฟล์ที่จะดาวน์โหลด, ข้อมูล) หลายไฟล์รวมเป็น .zip"""
    target = target_of(version, own, build)
    tag = "FL " + ".".join(map(str, target.tuple[:2]))
    results, made, used = [], [], set()
    for fid in json.loads(ids_json):
        it = files[fid]
        base, ext = os.path.splitext(it["name"])
        name, k = f"{base} [{tag}]{ext}", 2
        while name.lower() in used:
            name, k = f"{base} [{tag}] ({k}){ext}", k + 1
        try:
            f = fc.FLFile.from_bytes(it["data"])
            notes = fc.convert(f, target, True)
            data = f.to_bytes()
            fc.FLFile.from_bytes(data)   # ตรวจซ้ำว่าเขียนออกมาอ่านได้
        except Exception as e:
            results.append({"id": fid, "ok": False, "error": plugins.explain(e, _tr(lang))})
            continue
        used.add(name.lower())
        made.append((name, data))
        results.append({"id": fid, "ok": True, "name": name, "same": any(n.startswith(fc.NOTE_UPGRADE) for n in notes),
                        "lost": any("'?'" in n for n in notes)})
    if len(made) == 1:
        return json.dumps(results), made[0][0], made[0][1]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in made:
            z.writestr(name, data)
    return json.dumps(results), f"FST Converter [{tag}].zip", buf.getvalue() if made else b""
