# FST Converter

แปลงเวอร์ชั่นพรีเซ็ต (`.fst`) และโปรเจกต์ (`.flp`, ทดลอง) ของ FL Studio ให้เปิดในรุ่นเก่ากว่าได้ ใช้ฟรีในเบราว์เซอร์

- **ไฟล์ไม่ถูกส่งออกจากเครื่อง** ทุกอย่างแปลงในเบราว์เซอร์ของคุณ
- ตรวจเวอร์ชั่นของไฟล์ และบอกว่าแต่ละช่องใช้ปลั๊กอินอะไร
- เช็กได้ว่าในเครื่องมีปลั๊กอินครบไหม (Chrome / Edge บนคอม)
- ไฟล์ต้นฉบับไม่ถูกแก้ จะได้ไฟล์ใหม่เสมอ

ข้อจำกัด: ฟีเจอร์ที่มีเฉพาะใน FL รุ่นใหม่จะหายไปเมื่อแปลงลง และเครื่องที่เปิดต้องมีปลั๊กอินตัวเดียวกัน ส่วน `.flp` ยังเป็นตัวทดลอง เปิดเช็กก่อนใช้กับงานจริง

อยากรู้ว่าข้างในทำงานยังไง อ่านที่ [หลักการทำงาน](HOW-IT-WORKS.md)

## English

Convert FL Studio presets (`.fst`) and projects (`.flp`, experimental) so older FL Studio versions can open them. Free, and it runs entirely in your browser: your files are never uploaded. Originals are never changed. Features that only exist in newer FL Studio versions are dropped, and the target computer still needs the same plugins.

See [how it works](HOW-IT-WORKS.md#english-summary).

## Run it locally

Needs Python 3 and an internet connection (Pyodide is loaded from jsDelivr).

```
python serve.py
```

Then open http://localhost:8123. On Windows you can double-click `open-web.bat`.

## Hosting

`site/` is a plain static site with no build step. Publish that folder. `site/_headers` holds the security headers in the format Cloudflare Pages reads.

## License

Code: GNU General Public License v3.0, see `LICENSE`.

Third-party parts keep their own licenses: IBM Plex Sans Thai and Prompt fonts (SIL OFL 1.1, `site/font/`), Lucide icons (ISC, `site/icons-LICENSE.txt`), Discord logo from Simple Icons (CC0), Pyodide (MPL-2.0, loaded from a CDN).

FL Studio is a trademark of Image-Line. This project is not affiliated with or endorsed by Image-Line.
