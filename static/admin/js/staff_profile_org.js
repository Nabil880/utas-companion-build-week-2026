(function () {
  function parseData() {
    var el = document.getElementById("staff-org-data");
    if (!el) {
      return null;
    }
    try {
      return JSON.parse(el.textContent);
    } catch (e) {
      return null;
    }
  }

  function init() {
    var data = parseData();
    if (!data) {
      return;
    }
    var deptSel = document.getElementById("id_department");
    var unitSel = document.getElementById("id_unit");
    var specSel = document.getElementById("id_specialization");
    if (!deptSel || !unitSel || !specSel) {
      return;
    }
    var unitsByDept = data.unitsByDept || {};
    var specsByUnit = data.specsByUnit || {};

    function fillUnitOptions() {
      var d = deptSel.value || "";
      var units = unitsByDept[d] || [];
      var cur = unitSel.value;
      unitSel.innerHTML = "";
      var opt0 = document.createElement("option");
      opt0.value = "";
      opt0.textContent = "---------";
      unitSel.appendChild(opt0);
      units.forEach(function (u) {
        var o = document.createElement("option");
        o.value = u;
        o.textContent = u;
        unitSel.appendChild(o);
      });
      if (cur && units.indexOf(cur) >= 0) {
        unitSel.value = cur;
      }
    }

    function fillSpecOptions() {
      var u = unitSel.value || "";
      var hasKey = Object.prototype.hasOwnProperty.call(specsByUnit, u);
      var specs = hasKey ? specsByUnit[u] : undefined;
      var cur = specSel.value;
      specSel.innerHTML = "";
      var opt0 = document.createElement("option");
      opt0.value = "";
      opt0.textContent = "---------";
      specSel.appendChild(opt0);
      if (specs === undefined) {
        if (cur) {
          var leg = document.createElement("option");
          leg.value = cur;
          leg.textContent = cur;
          specSel.appendChild(leg);
          specSel.value = cur;
        }
      } else if (specs.length) {
        specs.forEach(function (s) {
          var o = document.createElement("option");
          o.value = s;
          o.textContent = s;
          specSel.appendChild(o);
        });
        if (cur && specs.indexOf(cur) >= 0) {
          specSel.value = cur;
        }
      }
    }

    deptSel.addEventListener("change", function () {
      fillUnitOptions();
      fillSpecOptions();
    });
    unitSel.addEventListener("change", fillSpecOptions);
    fillUnitOptions();
    fillSpecOptions();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
