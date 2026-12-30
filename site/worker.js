"use strict";
// ตัวแปลง Python ตัวเดียวกับโปรแกรม Windows ทำงานแยกจากหน้าเว็บ หน้าเว็บจึงไม่ค้างตอนแปลง
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.29.3/full/";
importScripts(PYODIDE + "pyodide.js");
const ready = (async () => {
  const py = await loadPyodide({indexURL: PYODIDE});
  for (const f of ["fstcore.py", "plugins.py", "webapi.py"]) {
    const r = await fetch("py/" + f);
    if (!r.ok) throw new Error(f + " " + r.status);
    py.FS.writeFile("/home/pyodide/" + f, await r.text());
  }
  return py.pyimport("webapi");
})();
ready.then(() => postMessage({ready: true}), e => postMessage({ready: false, error: String(e)}));
onmessage = async ({data: {id, fn, args}}) => {
  try {
    const api = await ready;
    let out = api[fn](...args), move = [];
    if (fn === "convert") {
      const [json, name, bytes] = [out.get(0), out.get(1), out.get(2)];
      const data = bytes.toJs(); bytes.destroy(); out.destroy();
      out = {results: JSON.parse(json), name, data}; move = [data.buffer];
    } else if (typeof out === "string") out = JSON.parse(out);
    postMessage({id, out}, move);
  } catch (e) { postMessage({id, error: String(e)}); }
};
