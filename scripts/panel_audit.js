// Click audit of the globe's drawer: paste into the browser console on /worldview, or
// page.evaluate(fs.readFileSync(...)) from any driver. Every panel heading is clicked
// twice and pressed twice (Enter); the result lists the panels that did not follow.
(function () {
  function shown(p) {
    var body = p.querySelector(':scope > .panel-body');
    return !!body && body.getBoundingClientRect().height > 0;
  }
  function press(h) {
    h.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  }
  var bad = [];
  var count = 0;
  document.querySelectorAll('.eu-rail-btn[data-group]').forEach(function (btn) {
    window.SDAEarthUI.open(btn.getAttribute('data-group'));
    document.querySelectorAll('.eu-group.eu-on .panel').forEach(function (p) {
      var h = p.querySelector(':scope > h3');
      if (!h || p.hidden) return;
      count++;
      var said = [];
      var was = shown(p);
      [function () { h.click(); }, function () { h.click(); },
        function () { press(h); }, function () { press(h); }].forEach(function (act, i) {
        act();
        var want = i % 2 ? was : !was;
        if (shown(p) !== want) said.push(['click 1', 'click 2', 'Enter 1', 'Enter 2'][i]);
      });
      if (said.length) bad.push(h.textContent + ': ' + said.join(', '));
    });
  });
  window.SDAEarthUI.close();
  return { panels: count, failing: bad };
})();
