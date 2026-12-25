// Runs the real agent_core, a Python package, inside this browser. The text never leaves it:
// this worker only ever fetches the files of this page.
import { loadPyodide } from "./built/pyodide/pyodide.mjs";

const here = new URL(".", import.meta.url).href;
async function get(path) {
  const answer = await fetch(here + path);
  if (!answer.ok) throw new Error(`${path}: ${answer.status}`);
  return answer.arrayBuffer();
}

const ready = (async () => {
  const [python, core, report] = await Promise.all([loadPyodide({ indexURL: `${here}built/pyodide/` }), get("built/agent_core.zip"), get("report.py")]);
  python.unpackArchive(core, "zip");
  python.FS.writeFile("report.py", new Uint8Array(report));
  python.runPython("import os, sys; sys.path.insert(0, os.getcwd())");
  return { files: python.FS, inspect: python.pyimport("report").inspect_json };
})();

const plain = (name) => name.replace(/[\\/:*?"<>|\0]/g, "_");
let newest = 0;

onmessage = async ({ data: { turn, profile, before, after } }) => {
  newest = turn;
  try {
    const { files, inspect } = await ready;
    if (turn !== newest) return;   // The visitor kept typing while Python was loading.
    const old = plain(before.name), now = plain(after.name) === old ? `after_${old}` : plain(after.name);
    files.writeFile(old, before.data); files.writeFile(now, after.data);
    const result = JSON.parse(inspect(profile, old, now));
    files.unlink(old); files.unlink(now);
    postMessage({ turn, result });
  } catch (problem) {
    postMessage({ turn, problem: String(problem) });
  }
};
