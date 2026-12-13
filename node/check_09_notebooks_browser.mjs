// Check 09: every notebook runs in the browser kernel, not only in CPython.
//
// The CPython runner (scripts/run_notebooks.py) is necessary and not sufficient: Pyodide
// carries different package versions -- pyproj 3.7.2 against 3.8.0 locally -- so a notebook
// can pass there and fail here. This executes each notebook in the kernel a learner
// actually gets, and fails on any error cell.
//
// Two callers, one operation. In CI this blocks publishing. The same "run everything while
// you have a network" is what a learner needs on the setup visit, because reaching the page
// is already a prerequisite and that is the moment to warm the kernel and find out what
// works. This file is the CI caller; the browser-side one would drive the same commands.
//
// Usage: node check_09_notebooks_browser.mjs [--only NAME] [--timeout SECONDS] [--show]
//   --show prints each notebook's printed output: no error cell is not the same as agreeing, since a check that
//   disagrees prints `agrees: False` and raises nothing (added 2026-11-05).
import {createServer} from 'node:http';
import {readFile, readdir} from 'node:fs/promises';
import {readFileSync, readdirSync} from 'node:fs';
import {extname, join, normalize} from 'node:path';
import {chromium} from 'playwright';

const OUTPUT = new URL('../_output/', import.meta.url).pathname;
const CONTENT = new URL('../content/', import.meta.url).pathname;
const MIME = {'.html':'text/html','.js':'text/javascript','.mjs':'text/javascript','.json':'application/json',
  '.css':'text/css','.wasm':'application/wasm','.svg':'image/svg+xml','.woff2':'font/woff2','.woff':'font/woff',
  '.ipynb':'application/json','.whl':'application/octet-stream','.map':'application/json','.ttf':'font/ttf',
  '.png':'image/png','.txt':'text/plain','.csv':'text/csv','.tif':'image/tiff','.nc':'application/x-netcdf'};

const argument = (flag, fallback) => {
  const at = process.argv.indexOf(flag);
  return at === -1 ? fallback : process.argv[at + 1];
};
const only = argument('--only', null);
const perNotebook = Number(argument('--timeout', '900')) * 1000;

/** Serves the built site. No framework: the site is static files and a 404 is a 404. */
async function serve(root) {
  const server = createServer(async (request, response) => {
    try {
      const path = normalize(decodeURIComponent(new URL(request.url, 'http://x').pathname))
        .replace(/^(\.\.[/\\])+/, '');
      let file = join(root, path);
      if (path.endsWith('/')) file = join(file, 'index.html');
      const body = await readFile(file);
      response.writeHead(200, {'content-type': MIME[extname(file)] || 'application/octet-stream'});
      response.end(body);
    } catch {
      response.writeHead(404);
      response.end('not found');
    }
  });
  await new Promise(resolve => server.listen(0, resolve));
  return server;
}

/** The open notebook, once JupyterLite has actually opened it. The widget present a second
 *  after load is not it: an earlier version of this read a transient widget and reported a
 *  five-cell notebook as having one cell. */
const openNotebook = (page, name) => page.waitForFunction(
  expected => {
    const widget = window.checkedNotebook;
    return widget?.context?.path === expected && (widget.content?.model?.cells?.length ?? 0) > 0;
  }, name, {timeout: 120000});

/** A Pyodide fatal error -- `null function` out of a wasm module, a failed assertion -- takes
 *  the kernel down without producing an error output, so no cell ever gets an execution count
 *  and a runner waiting for one waits for something that cannot happen. On 2026-10-11 that
 *  cost 28 minutes on `02-clip-vs-rasterio` and reported a timeout, which says nothing about
 *  the cause: the kernel had died within seconds, in GDAL, because fiona and rasterio both
 *  ship it. A check whose only failure mode is a timeout cannot tell a crash from slow work. */
const FATAL = /fatal error|null function|RuntimeError:|Aborted\(|unreachable executed/i;

/** Every kernel the page holds, shut down within 10 s; a wedged or closed page cannot stall teardown. */
async function shutdownKernels(page) {
  let timer;
  const done = page.evaluate(async () => {
    const services = window.jupyterapp?.serviceManager;
    if (!services) return;
    await services.sessions.shutdownAll();
    await services.kernels.shutdownAll();
  }).catch(() => {});
  try {
    await Promise.race([done, new Promise(resolve => { timer = setTimeout(resolve, 10000); })]);
  } finally {
    clearTimeout(timer);
  }
}

async function runNotebook(page, origin, name, fatal) {
  const started = Date.now();
  const fatalFrom = fatal.length;
  // A FRESH WORKSPACE AND NO KERNEL LEFT FROM THE NOTEBOOK BEFORE (2026-12-13). The page was loaded once per notebook
  // with JupyterLite's saved workspace, which reopened every notebook already run, and each kept its kernel: a notebook
  // took 6.6 s at the start and 150 s by the sixty-fifth, and the run then waited at 67-query-tables until the 6-hour
  // limit, every night since 2026-12-10. 67 alone passes in 8 s. `reset` opens the workspace empty, and the kernels are
  // shut down when each notebook is done (`shutdownKernels`). `reset` also drops `path`, so the notebook is opened by
  // command once the app has restored: with `?reset&path=` no notebook opened and every one timed out.
  await page.goto(`${origin}/lab/index.html?reset`, {timeout: 120000});
  await page.waitForFunction(() => !!window.jupyterapp, null, {timeout: 120000});
  // THE NOTEBOOK OPENED, NOT THE ACTIVE TAB (2026-12-13). An empty workspace opens the Launcher just after the app
  // restores; landing after the notebook it became the active tab, and a run reading the active tab waited its two
  // minutes on one notebook in sixty-six (50 in one run, 28 in the next). The widget the command returns is kept and
  // activated, and every read below is of it.
  await page.evaluate(async path => {
    await window.jupyterapp.restored;
    const widget = await window.jupyterapp.commands.execute('docmanager:open', {path});
    if (!widget) throw new Error(`JupyterLite could not open ${path}`);
    window.checkedNotebook = widget;
    window.jupyterapp.shell.activateById(widget.id);
  }, name);
  await openNotebook(page, name);
  // The kernel starts after the notebook opens, and Pyodide downloads on the first one.
  await page.waitForFunction(() => {
    const widget = window.checkedNotebook;
    return !!widget?.context?.sessionContext?.session?.kernel;
  }, null, {timeout: perNotebook});

  await page.evaluate(() => {
    window.jupyterapp.shell.activateById(window.checkedNotebook.id);
    return window.jupyterapp.commands.execute('notebook:run-all-cells');
  });

  // Done when every code cell has run **or** one has failed. The second half matters: a
  // raising cell stops the run, so the cells after it never get an execution count, and a
  // condition waiting only for "all executed" waits for something that will never happen.
  // The first version did exactly that and hung for the full fifteen minutes on each of the
  // two notebooks that actually fail -- a runner whose only failure mode is a timeout
  // cannot tell a broken notebook from a slow one.
  // Raced against the kernel dying, so a crash is reported as a crash and in seconds. The
  // watcher only ever rejects; the timer is cleared in the `finally` below either way.
  let watcher;
  const died = new Promise((_resolve, reject) => {
    watcher = setInterval(() => {
      if (fatal.length > fatalFrom) reject(new Error(`the kernel died: ${fatal[fatalFrom]}`));
    }, 500);
  });
  const executed = page.waitForFunction(() => {
    const cells = window.checkedNotebook.content.model.cells;
    let pending = false;
    for (let index = 0; index < cells.length; index++) {
      const cell = cells.get(index);
      if (cell.type !== 'code') continue;
      const outputs = cell.outputs;
      for (let position = 0; position < (outputs?.length ?? 0); position++)
        if (outputs.get(position).toJSON().output_type === 'error') return true;
      if (!cell.sharedModel.getSource().trim()) continue;
      if (cell.executionCount === null || cell.executionCount === undefined) pending = true;
    }
    return !pending;
  }, null, {timeout: perNotebook, polling: 1000});
  executed.catch(() => {});
  try {
    await Promise.race([executed, died]);
  } finally {
    clearInterval(watcher);
  }

  // Errors are read from the cell outputs, as the CPython runner does, rather than from CSS
  // classes: the model is the same thing the notebook saves.
  // Printed output is always read now (2026-11-26): it says whether the notebook ran its check at all, and what the
  // check concluded. --show also echoes it.
  const printed = await page.evaluate(() => {
    const text = [];
    const cells = window.checkedNotebook.content.model.cells;
    for (let index = 0; index < cells.length; index++) {
      const outputs = cells.get(index).outputs;
      for (let position = 0; position < (outputs?.length ?? 0); position++) {
        const output = outputs.get(position).toJSON();
        if (output.output_type === 'stream') text.push([].concat(output.text).join(''));
      }
    }
    return text.join('');
  });
  if (printed && process.argv.includes('--show')) console.log(printed.replace(/^/gm, '      '));
  const errors = await page.evaluate(() => {
    const found = [];
    const cells = window.checkedNotebook.content.model.cells;
    for (let index = 0; index < cells.length; index++) {
      const cell = cells.get(index);
      if (cell.type !== 'code') continue;
      const outputs = cell.outputs;
      for (let position = 0; position < (outputs?.length ?? 0); position++) {
        const output = outputs.get(position).toJSON();
        if (output.output_type === 'error')
          found.push({cell: index, ename: output.ename, evalue: String(output.evalue).slice(0, 160)});
      }
    }
    return found;
  });
  return {errors, printed, seconds: (Date.now() - started) / 1000};
}

// WHAT A NOTEBOOK'S OWN OUTPUT SAYS, beside its error cells (2026-11-26, Fieldwork's lab audit). A notebook whose check
// cannot run in this kernel says so, "Not runnable here: <why>", and is reported as CPython only rather than as a pass.
// And a check that prints `agrees: False` where every recorded result for that check agrees has regressed: no error
// cell is not the same as agreeing, and until now this passed it. A check recorded as partial (02, 26) is not held to
// agreement here.
const notHere = printed => /Not runnable here: ([^\n]*)/.exec(printed)?.[1] ?? null;
const recordedAgrees = name => {
  const number = name.slice(0, 2);
  const files = readdirSync(new URL('../content/results/', import.meta.url)).filter(f => f.startsWith(`check-${number}-`));
  return files.length > 0 && files.every(f =>
    JSON.parse(readFileSync(new URL(`../content/results/${f}`, import.meta.url), 'utf8')).agrees === true);
};

const server = await serve(OUTPUT);
const origin = `http://localhost:${server.address().port}`;
let notebooks = (await readdir(CONTENT)).filter(name => name.endsWith('.ipynb')).sort();
if (only) notebooks = notebooks.filter(name => name.includes(only));
if (!notebooks.length) {
  console.error('No notebooks found, which is itself a failure.');
  server.close();
  process.exit(1);
}

const browser = await chromium.launch();
// One context for every notebook, so Pyodide and its wheels are downloaded once. That is
// also what a learner's setup visit looks like.
const page = await browser.newPage();
const crashes = [];
page.on('pageerror', error => crashes.push(error.message.slice(0, 160)));
// Pyodide reports its fatal errors to the console, not as page errors, so both are watched.
page.on('console', message => {
  const text = message.text();
  if (FATAL.test(text)) crashes.push(text.replace(/\s+/g, ' ').slice(0, 160));
});

console.log(`Running ${notebooks.length} notebooks in the browser kernel`);
const failed = [], cpythonOnly = [];
for (const name of notebooks) {
  try {
    const {errors, printed, seconds} = await runNotebook(page, origin, name, crashes).finally(() => shutdownKernels(page));
    const why = notHere(printed);
    const regressed = !errors.length && !why && /agrees:\s*False/.test(printed) && recordedAgrees(name);
    const detail = errors.length
      ? `${errors.length} error cell${errors.length === 1 ? '' : 's'}; first at cell ${errors[0].cell}: ${errors[0].ename}: ${errors[0].evalue}`
      : why ? `CPython only: ${why}` : regressed ? 'prints agrees: False, and its recorded result agrees' : '';
    const status = errors.length || regressed ? 'FAIL' : why ? 'cpy ' : 'ok  ';
    console.log(`  ${status} ${name.padEnd(34)} ${seconds.toFixed(1).padStart(6)}s  ${detail}`);
    if (errors.length || regressed) failed.push(name);
    if (why) cpythonOnly.push(name);
  } catch (error) {
    const message = String(error.message).split('\n')[0];
    console.log(`  FAIL ${name.padEnd(34)}         ${message.slice(0, 160)}`);
    failed.push(name);
    // A dead browser is not a verdict on the remaining notebooks. Without this, killing the
    // run mid-way reported five false failures that read exactly like real ones.
    if (/Target page, context or browser has been closed|browserContext.*closed/.test(message)) {
      const remaining = notebooks.slice(notebooks.indexOf(name) + 1);
      if (remaining.length) console.log(`  -- browser gone; ${remaining.length} not attempted: ${remaining.join(', ')}`);
      break;
    }
  }
}
await browser.close();
server.close();

if (crashes.length) console.log(`  page errors: ${[...new Set(crashes)].join(' | ')}`);
if (failed.length) {
  console.error(`\n${failed.length} of ${notebooks.length} notebooks failed in the browser: ${failed.join(', ')}`);
  process.exit(1);
}
if (cpythonOnly.length)
  console.log(`\n${cpythonOnly.length} notebooks are CPython only and say why: ${cpythonOnly.join(', ')}`);
console.log(`\nAll ${notebooks.length} notebooks executed in the browser kernel with no error cells and no regressed check.`);
