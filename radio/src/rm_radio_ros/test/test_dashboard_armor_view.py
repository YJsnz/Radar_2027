from pathlib import Path
import subprocess


def test_dashboard_toggles_between_own_and_opponent_armor_ranges():
    root = Path(__file__).resolve().parents[4]
    script = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const root = process.argv[1];
const source = fs.readFileSync(root + '/radio/apps/match_rx/web/app.js', 'utf8');
const html = fs.readFileSync(root + '/radio/apps/match_rx/web/index.html', 'utf8');
const css = fs.readFileSync(root + '/radio/apps/match_rx/web/styles.css', 'utf8');
const start = source.indexOf('function armorCenterText(');
const end = source.indexOf('function renderRadarData(', start);
assert.ok(start >= 0 && end > start, 'armor render functions must be present');
const toggleMarker = '$("armorShowOpponent").addEventListener("change"';
const toggleStart = source.indexOf(toggleMarker);
const toggleEnd = source.indexOf('\n});', toggleStart) + 4;
assert.ok(toggleStart >= 0 && toggleEnd > toggleStart, 'opponent toggle must re-render the armor view');
assert.match(html, /id="armorShowOpponent" type="checkbox" aria-label="打开后显示对方 0x0A05 加固区"\s*\/>/);
assert.doesNotMatch(html.match(/<input id="armorShowOpponent"[^>]*>/)?.[0] || '', /checked/);
assert.match(css, /\.armor-damage-legend \[hidden\] \{ display: none; \}/);
assert.match(source, /ARMOR_OPPONENT_DEFAULT_GEOMETRY = Object\.freeze\(\{ widthMm: 135, heightMm: 55/);
assert.match(source, /ARMOR_OPPONENT_GEOMETRY_STORAGE_KEY = "match-rx\.adaptive-armor-opponent-geometry\.v2"/);
assert.match(source, /legacy\.widthMm === 55 && legacy\.heightMm === 135/);
const loaderStart = source.indexOf('function loadArmorOpponentGeometryCalibration()');
const loaderEnd = source.indexOf('\nfunction resolveArmorGeometry(', loaderStart);
assert.ok(loaderStart >= 0 && loaderEnd > loaderStart, 'opponent geometry loader must be present');
const makeLoaderContext = initial => {
  const storage = new Map(Object.entries(initial));
  const context = vm.createContext({
    armorNumber: value => Number(value) || 0,
    localStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
    },
  });
  context.ARMOR_OPPONENT_GEOMETRY_STORAGE_KEY = 'match-rx.adaptive-armor-opponent-geometry.v2';
  context.ARMOR_OPPONENT_LEGACY_GEOMETRY_STORAGE_KEY = 'match-rx.adaptive-armor-opponent-geometry.v1';
  vm.runInContext(source.slice(loaderStart, loaderEnd), context);
  return {context, storage};
};
const oldDefault = makeLoaderContext({
  'match-rx.adaptive-armor-opponent-geometry.v1': JSON.stringify({width_mm:55,height_mm:135}),
});
assert.equal(vm.runInContext('loadArmorOpponentGeometryCalibration()', oldDefault.context), null);
const oldCustom = makeLoaderContext({
  'match-rx.adaptive-armor-opponent-geometry.v1': JSON.stringify({width_mm:200,height_mm:100}),
});
const migrated = vm.runInContext('loadArmorOpponentGeometryCalibration()', oldCustom.context);
assert.equal(migrated.widthMm, 200);
assert.equal(migrated.heightMm, 100);
assert.deepEqual(JSON.parse(oldCustom.storage.get('match-rx.adaptive-armor-opponent-geometry.v2')),
  {width_mm:200,height_mm:100});

const nodes = new Proxy({}, {
  get(target, id) {
    if (typeof id !== 'string') return target[id];
    if (!target[id]) target[id] = {
      textContent: '', innerHTML: '', className: '', value: '', checked: false, hidden: false,
      disabled: false, style: {setProperty(name, value) { this[name] = value; }}, dataset: {}, getAttribute(name) { return this[name]; }, parentElement: {setAttribute() {}},
      listeners: {}, setAttribute(name, value) { this[name] = value; },
      addEventListener(type, fn) { this.listeners[type] = fn; },
    };
    return target[id];
  },
});
const context = vm.createContext({console, nodes, Date, Number, Math, Object, Array, assert});
vm.runInContext(`
  const $ = id => nodes[id];
  const get = (obj, path, fallback) => path.reduce((value, key) => value?.[key], obj) ?? fallback;
  const strategyPayload = (strategy, name) => (strategy?.[name]?.payload) || {};
  let ARMOR_PLATE_ART = {width:1197, height:1097, face:{x:103.6,y:103.6,width:990,height:988.9}};
  const state = {latest:{}};
  const normalizeRadarSide = side => String(side).toLowerCase() === 'blue' ? 'blue' : 'red';
  let armorGeometryCalibration = {widthMm:100,heightMm:100,source:'本机预览尺寸'};
  let armorOpponentGeometryCalibration = {widthMm:200,heightMm:100,source:'发送端检测面尺寸'};
  let latestAdaptiveArmorPayload = null;
  let armorStrategyDirty = false, armorGeometryDirty = false, armorQtSimulationActive = false;
  const document = {activeElement:null};
`, context);
vm.runInContext(source.slice(source.indexOf('function resolveRadarOwnSide('), source.indexOf('function updateRadarMapOrientation(')), context);
vm.runInContext(source.slice(start, end) + source.slice(toggleStart, toggleEnd), context);
vm.runInContext(`
  const payload = {
    radar: {data: {strategy: {
      RadarDecisionSync: {payload: {valid_radar_info_length:true, armor_fortify_active:true,
        fortify_center_x_mm:20, fortify_center_y_mm:30, fortify_radius_mm:10, remaining_fortify_opportunities:2}},
      RadarEnemyBuffStatus: {payload: {enemy_armor_fortification: {active:true,
        center_x_mm:70, center_y_mm:80, radius_mm:15}}},
    }}},
    adaptive_armor: {data: {schema:'shark.radar.adaptive_armor.v1', timestamp:Date.now()/1000,
      mode:'fixed_center', plate_width_mm:100, plate_height_mm:100, hit_points:[{x_mm:10,y_mm:15}],
      proposal:{x_ratio:0.25,y_ratio:0.75}}},
  };
  nodes.armorRobot.value = '3';
  payload.radar.data.side_source = 'vision';
  payload.radar.data.side = 'blue';
  renderAdaptiveArmor(payload);
  assert.equal(nodes.armorPlateImage.src, '/assets/armor-small-blue.png');
  assert.equal(nodes.armorPlateNumber.textContent, '3');
  assert.equal(nodes.armorShowOpponent.checked, false);
  assert.equal(nodes.armorPreviewTitle.textContent, '己方加固中心与区域预览');
  assert.equal(nodes.armorOwnCenter.textContent, '(20, 30) mm');
  assert.match(nodes.armorReinforcementOverlay.innerHTML, /armor-reinforcement-ellipse/);
  assert.match(nodes.armorAlgorithmOverlay.innerHTML, /armor-algorithm-center/);
  assert.match(nodes.armorHitPointsOverlay.innerHTML, /armor-hit-point/);

  nodes.armorShowOpponent.checked = true;
  nodes.armorShowOpponent.listeners.change();
  assert.equal(nodes.armorPreviewTitle.textContent, '对方公开加固中心与区域预览');
  assert.equal(nodes.armorPreviewCenterLabel.textContent, '对方加固中心');
  assert.equal(nodes.armorOwnCenter.textContent, '(70, 80) mm');
  assert.equal(nodes.armorOwnRadius.textContent, '15 mm');
  assert.match(nodes.armorReinforcementOverlay.innerHTML, /armor-opponent-reinforcement-ellipse/);
  assert.equal(nodes.armorPlateImage.src, '/assets/armor-small-red.png');
  assert.equal(nodes.armorAlgorithmOverlay.innerHTML, '');
  assert.equal(nodes.armorHitPointsOverlay.innerHTML, '');
  assert.match(nodes.armorRangeBadge.textContent, /0x0A05/);
  assert.equal(nodes.armorCircleAreaTitle.textContent, '对方公开加固圆面积');
  assert.equal(nodes.armorLegendStrategy.hidden, true);
  assert.equal(nodes.armorLegendHit.hidden, true);

  armorOpponentGeometryCalibration = {widthMm:135,heightMm:55,source:'用户确认的对方装甲板尺寸'};
  payload.radar.data.strategy.RadarEnemyBuffStatus.payload.enemy_armor_fortification = {active:true,
    center_x_mm:67.5, center_y_mm:27.5, radius_mm:10};
  renderAdaptiveArmor(payload);
  assert.match(nodes.armorReinforcementOverlay.innerHTML,
    new RegExp('cx="' + (ARMOR_PLATE_ART.face.x + ARMOR_PLATE_ART.face.width / 2) + '"'));
  assert.match(nodes.armorRangeNote.textContent, /135 × 55 mm/);

  for (const ownSide of ['red', 'blue']) {
    payload.radar.data.side = ownSide;
    for (const opponent of [false, true]) {
      nodes.armorShowOpponent.checked = opponent;
      const expectedSide = opponent ? (ownSide === 'red' ? 'blue' : 'red') : ownSide;
      for (const robot of ['1', '3', '4', '7']) {
        nodes.armorRobot.value = robot;
        renderAdaptiveArmor(payload);
        assert.equal(nodes.armorPlateImage.src,
          '/assets/armor-' + (robot === '1' ? 'large' : 'small') + '-' + expectedSide + '.png');
        assert.equal(nodes.armorPlateNumber.textContent, robot === '1' ? '' : robot === '7' ? '哨' : robot);
        const face = ARMOR_PLATE_ART.face;
        if (robot !== '1') {
          assert.equal(face.x, 113);
          assert.equal(face.y, 113);
          assert.equal(face.width, 1084);
          assert.equal(face.height, 1082);
        }
      }
    }
  }
  nodes.armorShowOpponent.checked = true;
  nodes.armorRobot.value = '3';
  armorOpponentGeometryCalibration = null;
  renderAdaptiveArmor(payload);
  assert.equal(nodes.armorReinforcementOverlay.innerHTML, '');
  assert.equal(nodes.armorOwnCenter.textContent, '(67.5, 27.5) mm');
  assert.match(nodes.armorRangeNote.textContent, /填写与发送端一致的检测面宽高/);
  assert.match(nodes.armorRangeBadge.textContent, /设置对方检测面尺寸/);

  armorOpponentGeometryCalibration = {widthMm:200,heightMm:100,source:'发送端检测面尺寸'};
  payload.radar.data.strategy.RadarEnemyBuffStatus.payload.enemy_armor_fortification = {active:false,
    center_x_mm:70, center_y_mm:80, radius_mm:0};
  renderAdaptiveArmor(payload);
  assert.equal(nodes.armorReinforcementOverlay.innerHTML, '');
  assert.match(nodes.armorRangeNote.textContent, /当前没有生效加固圆/);
  assert.equal(nodes.armorOwnCenter.textContent, '—');

  nodes.armorShowOpponent.checked = false;
  nodes.armorShowOpponent.listeners.change();
  assert.equal(nodes.armorPreviewTitle.textContent, '己方加固中心与区域预览');
  assert.equal(nodes.armorOwnCenter.textContent, '(20, 30) mm');
  assert.match(nodes.armorReinforcementOverlay.innerHTML, /armor-reinforcement-ellipse/);
  assert.match(nodes.armorAlgorithmOverlay.innerHTML, /armor-algorithm-center/);
`, context);
"""
    result = subprocess.run(["node", "-e", script, str(root)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
