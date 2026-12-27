(function () {
  "use strict";

  var LINKS = {
    pcloud: "https://partner.pcloud.com/r/159820",
    unraid: "https://unraid.net/pricing?via=b4de8c",
    hostinger: "https://www.hostinger.com/vps-hosting?REFERRALCODE=ZETQINFOOMAB",
    webdock: "https://webdock.io/?via=d447af",
  };

  var SIZE_PRESETS = [50, 250, 500, 2000];

  function formatStorage(gb) {
    if (!Number.isFinite(gb) || gb <= 0) return "0 GB";
    if (gb >= 1000) {
      var tb = gb / 1000;
      return (tb >= 10 ? tb.toFixed(1) : tb.toFixed(2)) + " TB (" + Math.round(gb).toLocaleString("en-US") + " GB)";
    }
    return Math.round(gb).toLocaleString("en-US") + " GB";
  }

  function formatUsd(n) {
    return "$" + Math.round(n).toLocaleString("en-US");
  }

  function calcPcloud(totalGb) {
    if (totalGb <= 500) {
      return { tier: "500 GB Lifetime", total: 199, note: "One-time payment, $0/mo recurring" };
    }
    if (totalGb <= 2000) {
      return { tier: "2 TB Lifetime", total: 399, note: "One-time payment, $0/mo recurring" };
    }
    if (totalGb <= 10000) {
      return { tier: "10 TB Lifetime", total: 1190, note: "One-time payment, $0/mo recurring" };
    }
    var packs = Math.ceil(totalGb / 10000);
    return {
      tier: packs + "× 10 TB Lifetime",
      total: packs * 1190,
      note: "Multi-pack estimate; pair with a home NAS above 10 TB",
    };
  }

  function calcUnraid(totalGb) {
    var neededWithHeadroom = totalGb * 1.2;
    var driveCount;
    var drivesLabel;
    var drivesCost;
    if (neededWithHeadroom <= 4000) {
      driveCount = 2;
      drivesLabel = "2× 4 TB mirrored HDDs";
      drivesCost = 180;
    } else if (neededWithHeadroom <= 8000) {
      driveCount = 2;
      drivesLabel = "2× 8 TB mirrored HDDs";
      drivesCost = 320;
    } else if (neededWithHeadroom <= 16000) {
      driveCount = 2;
      drivesLabel = "2× 16 TB mirrored HDDs";
      drivesCost = 560;
    } else {
      var pairs = Math.ceil(neededWithHeadroom / 16000);
      driveCount = pairs + 1;
      drivesLabel = driveCount + "× 16 TB parity array";
      drivesCost = driveCount * 280;
    }
    var license = driveCount > 6 ? 109 : 49;
    var licenseLabel = driveCount > 6 ? "Unleashed ($109)" : "Starter ($49)";
    return {
      tier: licenseLabel + " + " + drivesLabel,
      total: license + drivesCost,
      note: "Self-hosted NAS license + est. drives (reuses existing PC/case; excludes electricity)",
    };
  }

  function calcVps(totalGb) {
    if (totalGb <= 100) {
      return {
        tier: "Entry KVM VPS (~$5/mo × 60 mo)",
        total: 300,
        note: "Runs the archiver 24/7 with local NVMe for compact archives",
      };
    }
    if (totalGb <= 400) {
      return {
        tier: "Mid KVM VPS (~$9/mo × 60 mo)",
        total: 540,
        note: "Runs the archiver 24/7; back up encrypted snapshots off-site",
      };
    }
    return {
      tier: "Archiver VPS (~$5/mo × 60 mo)",
      total: 300,
      note: "24/7 compute host; pair with pCloud or Unraid for multi-TB cold storage",
    };
  }

  function mountCalculator(root) {
    if (!root || root.dataset.tcoCalcInit === "1") return;
    root.dataset.tcoCalcInit = "1";

    var defaultSize = parseFloat(root.getAttribute("data-default-size")) || 250;
    var defaultGrowth = parseFloat(root.getAttribute("data-default-growth")) || 100;

    var state = {
      sizeGb: defaultSize,
      growthGb: defaultGrowth,
    };

    root.innerHTML = [
      '<div class="tco-calc">',
      '  <div class="tco-calc__inputs">',
      '    <div class="tco-calc__field">',
      '      <label class="tco-calc__label" for="tco-size-num">Current archive size (GB)</label>',
      '      <div class="tco-calc__presets" role="group" aria-label="Archive size presets">',
      SIZE_PRESETS.map(function (gb) {
        var active = gb === state.sizeGb ? " tco-calc__preset--active" : "";
        var label = gb >= 1000 ? gb / 1000 + " TB" : gb + " GB";
        return '<button type="button" class="tco-calc__preset' + active + '" data-size="' + gb + '">' + label + "</button>";
      }).join(""),
      "      </div>",
      '      <div class="tco-calc__slider-row">',
      '        <input id="tco-size-range" class="tco-calc__range" type="range" min="10" max="4000" step="10" value="' + state.sizeGb + '" aria-label="Current archive size slider">',
      '        <input id="tco-size-num" class="tco-calc__number" type="number" min="1" max="50000" step="10" value="' + state.sizeGb + '">',
      '        <span class="tco-calc__unit">GB</span>',
      "      </div>",
      "    </div>",
      '    <div class="tco-calc__field">',
      '      <label class="tco-calc__label" for="tco-growth-num">Annual growth (GB / year)</label>',
      '      <div class="tco-calc__slider-row">',
      '        <input id="tco-growth-range" class="tco-calc__range" type="range" min="0" max="1000" step="10" value="' + state.growthGb + '" aria-label="Annual growth slider">',
      '        <input id="tco-growth-num" class="tco-calc__number" type="number" min="0" max="10000" step="10" value="' + state.growthGb + '">',
      '        <span class="tco-calc__unit">GB/yr</span>',
      "      </div>",
      "    </div>",
      "  </div>",
      '  <div class="tco-calc__summary" aria-live="polite">',
      '    <span>5-year archive size: <strong id="tco-5yr-total">—</strong></span>',
      '    <span class="tco-calc__summary-sub">Recommended capacity (+20% snapshot headroom): <strong id="tco-5yr-headroom">—</strong></span>',
      "  </div>",
      '  <div class="tco-calc__cards" aria-live="polite">',
      '    <div class="tco-calc__card" id="tco-card-pcloud">',
      '      <div class="tco-calc__card-head">',
      '        <a class="tco-calc__provider" href="' + LINKS.pcloud + '" target="_blank" rel="noopener noreferrer" data-ref-provider="pcloud">pCloud</a>',
      '        <span class="tco-calc__badge" id="tco-badge-pcloud">Off-site cloud</span>',
      "      </div>",
      '      <strong class="tco-calc__price" id="tco-price-pcloud">—</strong>',
      '      <span class="tco-calc__tier" id="tco-tier-pcloud">—</span>',
      '      <p class="tco-calc__note" id="tco-note-pcloud">—</p>',
      '      <a class="md-button tco-calc__btn" href="' + LINKS.pcloud + '" target="_blank" rel="noopener noreferrer" data-ref-provider="pcloud">View pCloud Lifetime plans</a>',
      "    </div>",
      '    <div class="tco-calc__card" id="tco-card-unraid">',
      '      <div class="tco-calc__card-head">',
      '        <a class="tco-calc__provider" href="' + LINKS.unraid + '" target="_blank" rel="noopener noreferrer" data-ref-provider="unraid">Unraid</a>',
      '        <span class="tco-calc__badge" id="tco-badge-unraid">Home NAS</span>',
      "      </div>",
      '      <strong class="tco-calc__price" id="tco-price-unraid">—</strong>',
      '      <span class="tco-calc__tier" id="tco-tier-unraid">—</span>',
      '      <p class="tco-calc__note" id="tco-note-unraid">—</p>',
      '      <a class="md-button tco-calc__btn" href="' + LINKS.unraid + '" target="_blank" rel="noopener noreferrer" data-ref-provider="unraid">View Unraid pricing</a>',
      "    </div>",
      '    <div class="tco-calc__card" id="tco-card-vps">',
      '      <div class="tco-calc__card-head">',
      '        <span class="tco-calc__provider">24/7 Archiver VPS</span>',
      '        <span class="tco-calc__badge">Always-on</span>',
      "      </div>",
      '      <strong class="tco-calc__price" id="tco-price-vps">—</strong>',
      '      <span class="tco-calc__tier" id="tco-tier-vps">—</span>',
      '      <p class="tco-calc__note" id="tco-note-vps">—</p>',
      '      <p class="tco-calc__vps-links">',
      '        <a href="' + LINKS.hostinger + '" target="_blank" rel="noopener noreferrer" data-ref-provider="hostinger"><strong>Hostinger VPS</strong></a> (<strong>up to 20% off</strong> first 12+ month plan, new customers) &middot; ',
      '        <a href="' + LINKS.webdock + '" target="_blank" rel="noopener noreferrer" data-ref-provider="webdock"><strong>Webdock</strong></a> (EU Linux VPS)',
      "      </p>",
      "    </div>",
      "  </div>",
      "</div>",
    ].join("\n");

    var sizeRange = root.querySelector("#tco-size-range");
    var sizeNum = root.querySelector("#tco-size-num");
    var growthRange = root.querySelector("#tco-growth-range");
    var growthNum = root.querySelector("#tco-growth-num");
    var presetBtns = root.querySelectorAll(".tco-calc__preset");

    var total5El = root.querySelector("#tco-5yr-total");
    var headroomEl = root.querySelector("#tco-5yr-headroom");

    var cardPcloud = root.querySelector("#tco-card-pcloud");
    var cardUnraid = root.querySelector("#tco-card-unraid");
    var badgePcloud = root.querySelector("#tco-badge-pcloud");
    var badgeUnraid = root.querySelector("#tco-badge-unraid");

    var pricePcloud = root.querySelector("#tco-price-pcloud");
    var tierPcloud = root.querySelector("#tco-tier-pcloud");
    var notePcloud = root.querySelector("#tco-note-pcloud");

    var priceUnraid = root.querySelector("#tco-price-unraid");
    var tierUnraid = root.querySelector("#tco-tier-unraid");
    var noteUnraid = root.querySelector("#tco-note-unraid");

    var priceVps = root.querySelector("#tco-price-vps");
    var tierVps = root.querySelector("#tco-tier-vps");
    var noteVps = root.querySelector("#tco-note-vps");

    function updatePresets() {
      presetBtns.forEach(function (btn) {
        var s = parseFloat(btn.getAttribute("data-size"));
        if (Math.abs(s - state.sizeGb) < 0.5) {
          btn.classList.add("tco-calc__preset--active");
        } else {
          btn.classList.remove("tco-calc__preset--active");
        }
      });
    }

    function render() {
      var total5yr = state.sizeGb + state.growthGb * 5;
      var headroom = total5yr * 1.2;

      var pc = calcPcloud(headroom);
      var un = calcUnraid(total5yr);
      var vps = calcVps(total5yr);

      total5El.textContent = formatStorage(total5yr);
      headroomEl.textContent = formatStorage(headroom);

      pricePcloud.textContent = formatUsd(pc.total) + " / 5 yr";
      tierPcloud.textContent = pc.tier + " (~$" + (pc.total / 60).toFixed(2) + "/mo eff.)";
      notePcloud.textContent = pc.note;

      priceUnraid.textContent = formatUsd(un.total) + " / 5 yr";
      tierUnraid.textContent = un.tier + " (~$" + (un.total / 60).toFixed(2) + "/mo eff.)";
      noteUnraid.textContent = un.note;

      priceVps.textContent = formatUsd(vps.total) + " / 5 yr";
      tierVps.textContent = vps.tier;
      noteVps.textContent = vps.note;

      if (pc.total <= un.total) {
        cardPcloud.classList.add("tco-calc__card--best");
        cardUnraid.classList.remove("tco-calc__card--best");
        badgePcloud.textContent = "Lowest 5-yr TCO";
        badgeUnraid.textContent = "Home NAS";
      } else {
        cardUnraid.classList.add("tco-calc__card--best");
        cardPcloud.classList.remove("tco-calc__card--best");
        badgeUnraid.textContent = "Best multi-TB (excl. power)";
        badgePcloud.textContent = "Off-site cloud";
      }

      updatePresets();
    }

    sizeRange.addEventListener("input", function () {
      state.sizeGb = Math.max(1, parseFloat(sizeRange.value) || 1);
      sizeNum.value = String(state.sizeGb);
      render();
    });

    sizeNum.addEventListener("input", function () {
      var v = parseFloat(sizeNum.value);
      if (Number.isFinite(v) && v > 0) {
        state.sizeGb = Math.min(50000, v);
        if (v > 50000) {
          sizeNum.value = String(state.sizeGb);
        }
        sizeRange.value = String(Math.min(4000, Math.max(10, state.sizeGb)));
        render();
      }
    });

    growthRange.addEventListener("input", function () {
      state.growthGb = Math.max(0, parseFloat(growthRange.value) || 0);
      growthNum.value = String(state.growthGb);
      render();
    });

    growthNum.addEventListener("input", function () {
      var v = parseFloat(growthNum.value);
      if (Number.isFinite(v) && v >= 0) {
        state.growthGb = Math.min(10000, v);
        if (v > 10000) {
          growthNum.value = String(state.growthGb);
        }
        growthRange.value = String(Math.min(1000, Math.max(0, state.growthGb)));
        render();
      }
    });

    presetBtns.forEach(function (btn) {
      btn.addEventListener("click", function () {
        var s = parseFloat(btn.getAttribute("data-size"));
        if (Number.isFinite(s)) {
          state.sizeGb = s;
          sizeRange.value = String(Math.min(4000, s));
          sizeNum.value = String(s);
          render();
        }
      });
    });

    render();
  }

  function initAll() {
    var nodes = document.querySelectorAll("[data-storage-tco-calculator]");
    nodes.forEach(mountCalculator);
  }

  if (typeof document$ !== "undefined" && document$.subscribe) {
    document$.subscribe(initAll);
  } else if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initAll);
  } else {
    initAll();
  }

  if (typeof MutationObserver !== "undefined" && document.documentElement) {
    var observer = new MutationObserver(function () {
      var unmounted = document.querySelector("[data-storage-tco-calculator]:not([data-tco-calc-init='1'])");
      if (unmounted) initAll();
    });
    observer.observe(document.documentElement, { childList: true, subtree: true });
  }
})();
