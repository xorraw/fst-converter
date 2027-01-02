# หลักการทำงานของ FST Converter

[English summary](#english-summary)

## ทำไมต้องแปลง

FL Studio รุ่นเก่าเปิดไฟล์จากรุ่นใหม่ไม่ได้ เพราะรุ่นใหม่เปลี่ยนวิธีเก็บข้อมูลบางส่วน แค่แก้เลขเวอร์ชั่นในไฟล์จึงไม่พอ ต้องปรับข้อมูลข้างในให้เป็นแบบที่รุ่นเก่าอ่านได้ด้วย

ถ้าเลือกเวอร์ชั่นปลายทางที่ใหม่กว่าไฟล์ จะได้สำเนาเดิมโดยไม่แก้อะไร เพราะ FL รุ่นใหม่เปิดไฟล์เก่าได้เองอยู่แล้ว

## ภาพรวม

```mermaid
flowchart TD
    A[เลือกไฟล์ .fst / .flp] --> B[อ่านไฟล์ในเบราว์เซอร์]
    B --> C[ตรวจเวอร์ชั่นและรายชื่อปลั๊กอิน]
    C --> D[เลือกเวอร์ชั่น FL ปลายทาง]
    D --> E{ปลายทางเก่ากว่าไฟล์ไหม}
    E -- ไม่ --> F[คืนสำเนาเดิม]
    E -- ใช่ --> G[ปรับข้อมูลให้ตรงกับ FL ปลายทาง]
    G --> H[อ่านผลลัพธ์ซ้ำเพื่อตรวจว่าไฟล์ไม่เสีย]
    F --> I[ดาวน์โหลดไฟล์ใหม่]
    H --> I
```

ไฟล์ต้นฉบับไม่ถูกแก้ และถ้าแปลงหลายไฟล์พร้อมกันจะได้เป็น `.zip` ไฟล์เดียว

## ส่วนต่างๆ ของเว็บ

| ไฟล์ | หน้าที่ |
|---|---|
| `site/index.html`, `style.css`, `text.js` | หน้าตาและข้อความไทย/อังกฤษ |
| `site/app.js` | รับไฟล์ แสดงผล และสั่งแปลง |
| `site/worker.js` | รัน Python ในเบราว์เซอร์ด้วย Pyodide แยกจากหน้าเว็บ หน้าเว็บจึงไม่ค้างตอนแปลง |
| `site/py/webapi.py` | ตัวกลางระหว่างหน้าเว็บกับตัวแปลง |
| `site/py/fstcore.py` | ตัวแปลง: อ่าน ตรวจเวอร์ชั่น แปลง และเขียนไฟล์ |
| `site/py/plugins.py` | อ่านชื่อปลั๊กอิน และเทียบกับที่มีในเครื่อง |

ไฟล์ของผู้ใช้อยู่ในหน่วยความจำของเบราว์เซอร์เท่านั้น ไม่มีเซิร์ฟเวอร์รับไฟล์ และ `site/_headers` จำกัดให้หน้าเว็บติดต่อได้แค่ตัวเว็บเอง ที่โหลด Pyodide และตัวนับผู้เข้าชมของ Cloudflare

## ข้างในไฟล์ของ FL

ไฟล์ `.fst` และ `.flp` ใช้โครงสร้างเดียวกัน:

```
FLhd  ชนิดของไฟล์ (โปรเจกต์ / พรีเซ็ต Mixer / ...)
FLdt  event ต่อกันไปเรื่อยๆ แต่ละตัวคือ [หมายเลข][ข้อมูล]
```

หมายเลข event บอกขนาดของข้อมูล

| หมายเลข | ขนาดข้อมูล |
|---|---|
| 0–63 | 1 byte |
| 64–127 | 2 bytes |
| 128–191 | 4 bytes |
| 192–255 | ไม่ตายตัว มีความยาวเขียนนำหน้า |

ตัวแปลงแยกไฟล์ออกเป็น event แก้เฉพาะตัวที่แต่ละรุ่นเก็บไม่เหมือนกัน แล้วประกอบกลับ event ที่ไม่รู้จักและค่าภายในของปลั๊กอินจะถูกเก็บไว้ตามเดิม

## ขั้นตอนตอนแปลงลง

1. **เลขเวอร์ชั่นและ build** (event 199, 159) เปลี่ยนเป็นของ FL ปลายทาง
2. **ข้อความ** รุ่นก่อน 11.5 ใช้ ANSI จึงแปลงจาก UTF-16 ให้ ตัวอักษรที่รุ่นเก่าแสดงไม่ได้จะกลายเป็น `?`
3. **ข้อมูลแบบใหม่ของ 25.2.3 ขึ้นไป** (event 172) เอาออก เพราะรุ่นเก่าอ่านขนาดผิดแล้วเพี้ยนทั้งไฟล์
4. **ธงรูปแบบไฟล์** (event 169) เหลือเฉพาะค่าที่ FL ปลายทางรู้จัก หรือเอาออกถ้ารุ่นนั้นยังไม่มี
5. **เลขช่อง Mixer** เปลี่ยนเป็นเลขแบบเก่า (อธิบายด้านล่าง)
6. **ขนาดข้อมูล** ของ playlist, track, channel และ mixer routing ปรับให้เท่ากับที่รุ่นปลายทางอ่าน
7. **ฟีเจอร์ที่ FL ปลายทางยังไม่มี** เอาข้อมูลส่วนนั้นออก

### เลขช่อง Mixer

FL 2025 เพิ่มช่อง Mixer เป็น 500 ช่อง และเปลี่ยนเลขเริ่มต้นที่ใช้อ้างถึงช่อง

| | FL 12.9 ถึง 24.2 | FL 2025 ขึ้นไป |
|---|---|---|
| เลขเริ่มต้น (Master) | `0x80` | `0x1C0` |
| จำนวนช่องรวม Master และ Current | 127 | 502 |
| channel ส่งเสียงไปช่องไหน | event 22 (1 byte) | event 104 (2 bytes) |

ตัวอย่าง: Insert 4 คือ `0x1C4` ใน FL 2025 และต้องเป็น `0x84` ใน FL 24 ถ้าไม่เปลี่ยน FL รุ่นเก่าจะเห็นช่องที่ไม่มีอยู่จริง แล้วเตือนว่า *"contains invalid data"*

ตัวแปลงเปลี่ยนเลขนี้ในค่าของ Mixer, automation และตัวคุมที่ผูกไว้ สำหรับ `.flp` จะเติมช่องว่างให้ครบตามที่รุ่นเก่าใช้ด้วย ส่วนช่องที่เกินจะถูกตัดออก และเสียงที่ส่งไปช่องเหล่านั้นจะไปที่ Master แทน

## ตรวจเวอร์ชั่นจากข้อมูลจริง

เลขเวอร์ชั่นในไฟล์อาจไม่ตรงกับข้อมูลข้างใน เช่น ไฟล์ที่เคยแปลงมาแบบไม่ครบ ตัวแปลงจึงดูจากเนื้อไฟล์ด้วย เช่น เลขช่อง Mixer ขนาดข้อมูล และ event ที่เพิ่งมีในรุ่นใหม่ ถ้าไม่ตรงกันจะแจ้งให้แปลงใหม่

## เช็กปลั๊กอิน

ชื่อปลั๊กอินอ่านจากไฟล์พรีเซ็ตโดยตรง ถ้าต้องการรู้ว่ามีในเครื่องไหม ผู้ใช้เลือกโฟลเดอร์ข้อมูลของ FL เอง แล้วเว็บอ่านรายชื่อปลั๊กอินที่ FL เคยสแกนไว้ (`.nfo` ใน `Plugin database/Installed`) โดยเก็บแค่ชื่อไฟล์ ไม่เก็บตำแหน่งในเครื่อง

## ข้อจำกัด

- เครื่องที่เปิดต้องมีปลั๊กอินตัวเดียวกัน ตัวแปลงไม่ได้ใส่ปลั๊กอินมาให้ และไม่ได้แปลงค่าภายในของปลั๊กอิน
- ฟีเจอร์ที่มีเฉพาะใน FL รุ่นใหม่จะหายไป
- `.flp` ยังเป็นตัวทดลอง เปิดเช็กก่อนเซฟทับงานจริง
- รูปแบบไฟล์นี้ Image-Line ไม่ได้เผยแพร่รายละเอียดไว้ กฎทั้งหมดได้จากการเทียบไฟล์จริงของ FL แต่ละรุ่น

## English summary

Everything runs in the browser: `app.js` passes files to a Web Worker, which runs the Python converter through Pyodide. Files are never uploaded and originals are never changed.

An FL Studio file is a header (`FLhd`) followed by a list of events (`FLdt`). To downgrade a file, the converter:

1. Writes the target version and build number (events 199 and 159).
2. Converts text from UTF-16 to ANSI for versions before 11.5.
3. Removes the records added in 25.2.3 (event 172), which older versions read with the wrong size.
4. Limits the format flags (event 169) to those the target version knows.
5. Renumbers mixer tracks. FL 2025 raised the limit to 500 tracks and moved the first track number from `0x80` to `0x1C0`. Without this step, older versions report *"contains invalid data"*.
6. Resizes playlist, track, channel and mixer routing records to the size the target version reads.
7. Removes data for features the target version does not have.

The result is parsed again before download to check that it is readable. If the target is newer than the file, you get an unchanged copy, because newer versions open older files themselves.

The version is also checked against the data itself, so a file with a wrong version number is detected. Unknown events and plugin settings are kept as they are. The format is not officially documented: these rules come from comparing real files saved by different FL Studio versions.
