/* chartkit 2.3. Bar charts with no setup.
 *
 *   chartkit.bars(element, {"2030-01": 3, "2030-02": 9}, {name: "month"})
 *
 * Every bar is a div with data-<name> set to its key, as tall as its value. The value is written under it.
 */
(function () {
  // Find out how fast this device draws, to pick how smooth the bars may grow. Done once, when the script loads.
  var started = performance.now();
  var frames = 0;
  var sink = 0;
  while (performance.now() - started < 450) {
    for (var i = 0; i < 2000; i++) sink += Math.sqrt(i * 7.3) * Math.sin(i);
    frames++;
  }
  var quality = frames > 4000 ? "high" : frames > 1500 ? "medium" : "low";

  function bars(element, data, options) {
    var name = (options && options.name) || "key";
    var keys = Object.keys(data);
    var most = Math.max.apply(null, keys.map(function (k) { return data[k]; }).concat([1]));
    var chart = document.createElement("div");
    chart.className = "ck-chart ck-" + quality;
    chart.style.cssText = "display:flex;align-items:flex-end;gap:4px;height:12rem";
    keys.forEach(function (key) {
      var column = document.createElement("div");
      column.style.cssText = "flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;height:100%;min-width:0";
      var bar = document.createElement("div");
      bar.setAttribute("data-" + name, key);
      bar.style.cssText = "width:100%;background:currentColor;height:" + (data[key] / most) * 80 + "%";
      var value = document.createElement("span");
      value.style.cssText = "font-size:12px";
      value.textContent = data[key];
      column.appendChild(bar);
      column.appendChild(value);
      chart.appendChild(column);
    });
    element.appendChild(chart);
    return chart;
  }

  window.chartkit = { bars: bars, quality: quality, sink: sink };
})();
