const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function analysis(kind, available) {
  const elements = new Map(), posts = [], results = [];
  function element(name) {
    if (!elements.has(name)) elements.set(name, {
      classList: {add() {}, remove() {}, toggle() {}},
      addEventListener() {},
      querySelector(child) {return element(name + ' ' + child);},
    });
    return elements.get(name);
  }
  const report = {
    id: 'saved:harbor', label: 'Harbor', available, can_explore: true, reason: 'No eligible grades',
    grades: {default: {graded: available ? 36 : 0}, exploratory: {graded: 112}},
  };
  const context = vm.createContext({
    window: {}, document: {title: 'Model', querySelectorAll: () => []},
    history: {replaceState() {}}, location: {pathname: '/' + kind + '/'}, URLSearchParams,
    setInterval, clearInterval, setTimeout, clearTimeout, performance: {now: () => 0},
    fetch: async (url, init) => {
      if (init.body) posts.push(JSON.parse(init.body));
      const response = url.startsWith('/api/analysis/datasets') ? {datasets: [report]}
        : {id: 'job', status: 'complete', label: report.label, ...posts.at(-1), result: {}};
      return {ok: true, status: 200, json: async () => response};
    },
  });
  vm.runInContext(fs.readFileSync('src/coastwise/static/live-results.js', 'utf8'), context);
  const live = context.window.CoastwiseLive.mount({
    kind, host: element('bar'), published: 'Published',
    onResult: (_, job) => results.push(job.include_estimates),
    onReset: () => live.showPublished(),
  });
  const panel = element('bar .cw-grade-choice');
  return {live, results, posts, report, panel, button: panel.querySelector('button')};
}

for (const kind of ['forecast', 'feature-importance']) {
  test(kind + ' requires explicit opt-in on an estimate-only report', async () => {
    const {live, posts, results, report, panel, button} = analysis(kind, false);
    assert.equal(await live.run(report.id, report.label), false);
    assert.equal(posts.length, 0);
    assert.equal(panel.hidden, false);
    assert.equal(button.textContent, 'Include model estimates');
    assert.equal(await button.onclick(), true);
    assert.deepEqual(posts, [{dataset: report.id, include_estimates: true}]);
    assert.match(panel.querySelector('strong').textContent, /Exploratory results · Includes 112 model estimates/);
    assert.equal(button.textContent, 'Return to published results');
    button.onclick();
    assert.equal(panel.hidden, true);
    assert.deepEqual(results, [true]);
  });

  test(kind + ' keeps a mixed report in default mode until the user changes it', async () => {
    const {live, results, report, panel, button} = analysis(kind, true);
    assert.equal(await live.run(report.id, report.label), true);
    await button.onclick();
    assert.match(panel.querySelector('strong').textContent, /76 model estimates/);
    assert.equal(button.textContent, 'Use verified grades only');
    await button.onclick();
    assert.deepEqual(results, [false, true, false]);
    assert.equal(button.textContent, 'Include model estimates');
  });
}
