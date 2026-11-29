// Opening and closing the drawer's panels: one listener for all of them, on the element
// that holds them. A module builds <div class="panel"><h3/><div class="panel-body"/></div>
// and adds no handler of its own to the heading (two handlers cancel out). A module that
// has something to do when its panel opens sets panel.sdaOnOpen.

(function (global) {
  'use strict';

  function has(n, c) { return !!(n && n.classList && n.classList.contains(c)); }

  // The panel whose own heading this node is, or is inside of.
  function panelOf(node, root) {
    for (var n = node; n && n !== root; n = n.parentNode) {
      if (n.tagName === 'H3' && has(n.parentNode, 'panel')) return n.parentNode;
    }
    return null;
  }

  function mark(panel) {
    var h = panel.querySelector && panel.querySelector('h3');
    if (h && h.parentNode === panel) h.setAttribute('aria-expanded', has(panel, 'collapsed') ? 'false' : 'true');
  }

  // A heading works from the keyboard and says whether it is open.
  function dress(root) {
    Array.prototype.forEach.call(root.querySelectorAll('h3'), function (h) {
      if (!has(h.parentNode, 'panel')) return;
      h.setAttribute('tabindex', '0');
      h.setAttribute('role', 'button');
      mark(h.parentNode);
    });
  }

  function toggle(panel) {
    panel.classList.toggle('collapsed');
    mark(panel);
    if (!has(panel, 'collapsed') && typeof panel.sdaOnOpen === 'function') panel.sdaOnOpen();
    return !has(panel, 'collapsed');
  }

  function wire(root) {
    if (!root || root.sdaPanelsWired) return false;
    root.sdaPanelsWired = true;
    root.addEventListener('click', function (e) {
      if (/^(INPUT|BUTTON|SELECT|A)$/.test(e.target.tagName)) return;
      var p = panelOf(e.target, root);
      if (p) toggle(p);
    });
    root.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      if (e.target.tagName !== 'H3' || e.ctrlKey || e.altKey || e.metaKey) return;
      var p = panelOf(e.target, root);
      if (!p) return;
      e.preventDefault();       // Space would scroll the drawer
      e.stopPropagation();      // and is a shortcut of the globe
      toggle(p);
    });
    dress(root);
    if (typeof global.MutationObserver === 'function') {
      new global.MutationObserver(function (list) {
        var added = false;
        list.forEach(function (rec) {
          if (rec.type === 'childList') added = added || rec.addedNodes.length > 0;
          else if (has(rec.target, 'panel')) mark(rec.target);
        });
        if (added) dress(root);
      }).observe(root, { subtree: true, childList: true, attributes: true, attributeFilter: ['class'] });
    }
    return true;
  }

  global.SDAPanels = { wire: wire, toggle: toggle, panelOf: panelOf };
})(typeof window !== 'undefined' ? window : this);
