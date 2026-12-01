/* Print page for labels: open the print dialog right away; the button opens it again. */
(function () {
  "use strict";
  function print() { window.print(); }
  document.addEventListener("DOMContentLoaded", function () {
    var btn = document.querySelector("[data-print]");
    if (btn) btn.addEventListener("click", print);
    if (document.body.hasAttribute("data-autoprint")) {
      // after the fonts are there – otherwise the first label may be printed with a fallback font
      (document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve()).then(function () {
        setTimeout(print, 150);
      });
    }
  });
})();
