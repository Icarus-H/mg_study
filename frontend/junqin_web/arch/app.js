import {apps, groups, resources, difyLanes, difyEdges, nodes, lanes, edges, chains} from './data.js';

const $ = id => document.getElementById(id);
const local = ['127.0.0.1', 'localhost', '::1', '[::1]'].includes(location.hostname);
const difyOrigin = local ? 'https://192.168.2.137' : 'https://' + location.hostname + ':8080';
$('console').href = difyOrigin;

const icons = {
  globe: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M2 12h20M12 2q-9 10 0 20 9-10 0-20Z',
  screen: 'M2 4h20v13H2zM12 17v4m-5 0h10',
  phone: 'M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2ZM10 18h4',
  map: 'M9 2h6v6H9zM2 16h6v6H2zm14 0h6v6h-6zM12 8v4m-7 4v-4h14v4',
  hub: 'M9 9h6v6H9zM12 2v7m0 6v7M2 12h7m6 0h7M9 5l3-3 3 3M9 19l3 3 3-3M5 9l-3 3 3 3m14-6 3 3-3 3',
  flow: 'M3 4h6v6H3zM15 14h6v6h-6zM9 7h7q2 0 2 2v5M6 10v5q0 2 2 2h7',
  book: 'M2 4q5-1 10 2 5-3 10-2v15q-5-1-10 2-5-3-10-2zM12 6v15',
  database: 'M3 6a9 4 0 1 0 18 0 9 4 0 1 0-18 0v12a9 4 0 0 0 18 0V6M3 12a9 4 0 0 0 18 0',
  chip: 'M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3',
  reset: 'M3 4v6h6M3 10a9 9 0 1 1 2 8'
};
const icon = name => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${icons[name]}"/></svg>`;
const number = i => String(i + 1).padStart(2, '0');
const catalog = {...resources, ...Object.fromEntries(apps.map(a => [a.key, a]))};
const mobile = matchMedia('(max-width: 1040px)');
let dify = false;
let group = groups[0];
let selected = '';
let links = [];
let story = 0;
let step = 0;
let timer;

$('reset').insertAdjacentHTML('afterbegin', icon('reset'));
$('owner').add(new Option('全部开发者', ''));
for (const name of new Set(apps.map(a => a.owner))) $('owner').add(new Option(name, name));
$('owner').onchange = renderMap;
$('groups').innerHTML = groups.map(name => `<button>${name}</button>`).join('');
$('groups').onclick = event => {
  if (event.target.tagName !== 'BUTTON') return;
  group = event.target.textContent;
  renderMap();
};

function card(key, lane) {
  const item = (dify ? catalog : nodes)[key];
  const {title, note, icon: glyph, port, count, extra, owner, id} = item;
  const tag = count || port;
  const sub = id ? item.group + ' · ' + owner : note;
  const caption = id ? '[V1] ' + title : title;
  return `<div class="node ${key}" data-key="${key}" data-lane="${lane}">
    <button aria-pressed="false" class="select">
      ${glyph ? icon(glyph) : ''}
      <span><strong>${caption}</strong><small>${sub}</small>
        ${extra ? `<small>${extra}</small>` : ''}
        ${key === 'gateway' ? '<small>CVM :80 / Dify HTTPS :8080</small>' : ''}
      </span>
      ${tag ? `<code>${tag}</code>` : ''}
    </button>
    ${!dify && item.group ? `<a href="#dify" aria-label="查看${title}应用">↗</a>` : ''}
  </div>`;
}

function renderMap() {
  $('map').append($('detail'));
  selected = '';
  $('filters').hidden = !dify;
  for (const button of $('groups').children) button.setAttribute('aria-pressed', button.textContent === group);
  const matches = apps.filter(a => (group === '全部' || group === a.group) &&
    (!$('owner').value || $('owner').value === a.owner));
  const keys = new Set(matches.map(a => a.key));
  for (const [a, b] of difyEdges) if (keys.has(a) && resources[b]) keys.add(b);
  links = dify ? difyEdges.filter(([a,b]) => keys.has(a) && keys.has(b)) : edges;
  $('hint').textContent = dify
    ? `${matches.length} / 12 个应用 · 实线为工具与资源调用，虚线为发布关联或经后端协作。`
    : '选择节点，查看直接上下游与权限边界。点击 ↗ 查看对应应用。';
  $('lanes').classList.toggle('rail', dify && keys.has('audit') && keys.has('models'));
  $('lanes').innerHTML = (dify ? difyLanes : lanes).map(([title, ...ids], i) => {
    const visible = ids.filter(key => !dify || keys.has(key));
    if (!visible.length) return '';
    return `<section class="lane"><h2><span>${number(i)}</span>${title}</h2>
      <div class="stack">${visible.map(key => card(key, i)).join('')}</div></section>`;
  }).join('');
  if (!$('lanes').children.length) {
    $('lanes').innerHTML = '<p>当前分组没有该开发者的应用。请更换筛选条件或<button id="clear">显示全部</button>。</p>';
    $('clear').onclick = () => { group = '全部'; $('owner').value = ''; renderMap(); };
  }
  selectNode('');
}

function field(name, value) {
  return `<div><dt>${name}</dt><dd>${value}</dd></div>`;
}

function showDetails(item) {
  const panel = $('detail');
  const heading = item.id ? '[V1] ' + item.title : item.title;
  let action = '';
  let fields = field('负责人', item.owner);
  if (item.id) {
    fields += field('发布应用', item.group + ' · ' + item.mode + (item.tool ? ' · ' + item.tool : '')) +
      field('内部节点流水线', item.pipeline) + field('输入', item.input) + field('输出', item.output) +
      field('FastAPI 回调', item.callback || (item.entry ? '无直接回调，业务入口 ' + item.entry : '无直接回调')) +
      field('知识库与模型', item.resources);
    action = `<a class="solid" href="${difyOrigin}/app/${item.id}/workflow" target="_blank" rel="noopener noreferrer">打开 Dify 画布 ↗</a>`;
  } else {
    fields += field('端口或入口', item.port || item.href || 'Dify · 编排与资源') +
      field('核心职责', item.duty) + field('代表接口或节点', `<code>${item.api}</code>`) + field('安全与权限', item.guard);
    if (item.group) action = '<a class="solid" href="#dify">查看 Dify 应用</a>';
    else if (item.href) action = `<a class="solid" href="${item.href}">打开入口 ↗</a>`;
    else if (item.story !== undefined) action = '<a class="solid" href="#chains">查看业务链路</a>';
    else action = `<a class="solid" href="${difyOrigin}" target="_blank" rel="noopener noreferrer">打开 Dify 控制台 ↗</a>`;
  }
  const data = dify ? catalog : nodes;
  const related = links.filter(pair => pair.slice(0,2).includes(selected)).map(([a,b,via]) =>
    (a === selected ? '下游 ' + data[b].title : '上游 ' + data[a].title) + (via ? '（' + via + '）' : ''));
  if (related.length) fields += field('直接关联', related.join('、'));
  panel.innerHTML = `<div class="heading"><h2>${heading}</h2>${action}<button id="back">重置高亮</button></div><dl>${fields}</dl>`;
  $('back').onclick = () => {
    document.querySelector('.node.active button')?.focus();
    selectNode('');
  };
  if (item.group && !dify) panel.querySelector('a').onclick = () => setGroup(item.group);
  if (item.story !== undefined) panel.querySelector('a').onclick = () => {story = item.story;};
}

function setGroup(value) {
  group = value;
  $('owner').value = '';
}

function placeDetail() {
  if (mobile.matches && selected) document.querySelector('.node.active').after($('detail'));
  else $('map').append($('detail'));
}
mobile.addEventListener('change', placeDetail);

function selectNode(key) {
  selected = key;
  const related = new Set(links.filter(([a,b]) => a === key || b === key).flatMap(([a,b]) => [a,b]));
  for (const el of document.querySelectorAll('.node')) {
    const id = el.dataset.key;
    el.classList.toggle('active', id === key);
    el.classList.toggle('linked', id !== key && related.has(id));
    el.classList.toggle('dim', !!key && key !== id && !related.has(id));
    el.firstElementChild.setAttribute('aria-pressed', key === id);
  }
  $('reset').disabled = !key;
  placeDetail();
  if (key) {
    showDetails((dify ? catalog : nodes)[key]);
    if (mobile.matches) document.querySelector('.node.active').scrollIntoView({block: 'start'});
    else $('detail').scrollIntoView({block: 'nearest'});
  } else {
    $('detail').innerHTML = dify ? '' :
      '<p>拓扑按业务用途归组，前置路由与投诉处理计入员工端。应用清单按发布分类归档，公共底座 5 个、客服端 1 个、学生端 3 个、员工端 3 个。</p>';
  }
  draw();
}
$('reset').onclick = () => selectNode('');
$('lanes').onclick = event => {
  const key = event.target.closest('.node')?.dataset.key;
  if (!key) return;
  if (event.target.closest('a')) setGroup(nodes[key].group);
  else selectNode(key === selected ? '' : key);
};

// 线只占用列间留白。跨列走底部，纵向布局走右侧空白。
function draw() {
  if ($('map').hidden) return;
  const root = $('board').getBoundingClientRect();
  const coordinates = {};
  for (const el of document.querySelectorAll('.node')) {
    const r = el.getBoundingClientRect();
    coordinates[el.dataset.key] = {
      left: r.left-root.left, right: r.right-root.left,
      y: r.top-root.top+r.height/2, lane: Number(el.dataset.lane)
    };
  }
  const strokes = [[], []];
  links.forEach(([from, to, via], i) => {
    const a = coordinates[from], b = coordinates[to];
    const active = selected === from || selected === to;
    const x = a.right, y = a.y, end = b.y;
    let z = b.left;
    let path;
    if (mobile.matches || a.lane === b.lane) {
      z = b.right;
      const rail = x + 10 + (i % 6)*4;
      path = `M${x},${y} Q${rail},${y} ${rail},${y+10} V${end-10} Q${rail},${end} ${z},${end}`;
    } else if (b.lane - a.lane > 1) {
      const rail = root.height - (to === 'db' ? 15 : 6 + (i % 6)*3);
      path = `M${x},${y} q16,0 16,16 V${rail-12} q0,12 12,12 H${z-28} q12,0 12,-12 V${end+16} q0,-16 16,-16`;
    } else {
      const mid = (x+z)/2;
      path = `M${x},${y} C${mid},${y} ${mid},${end} ${z},${end}`;
    }
    strokes[Number(active)].push(`<path d="${path}" class="${via ? 'via' : ''}" marker-end="url(#${active ? 'focusArrow' : 'arrow'})"/>`);
  });
  const marker = id => `<marker id="${id}" viewBox="0 0 8 8" markerUnits="userSpaceOnUse" markerWidth="7" markerHeight="7" refX="8" refY="4" orient="auto"><path d="M0 0L8 4 0 8Z"/></marker>`;
  $('wires').innerHTML = `<defs>${marker('arrow')}${marker('focusArrow')}</defs>
    <g opacity="${selected ? 0.2 : 1}">${strokes[0].join('')}</g><g class="hot">${strokes[1].join('')}</g>`;
}
new ResizeObserver(draw).observe($('board'));
window.addEventListener('resize', draw);

function pause() {
  clearInterval(timer);
  timer = null;
  $('play').textContent = '自动播放';
}

function showStep(index) {
  const list = chains[story].steps;
  step = index;
  if (step === list.length-1) pause();
  $('prev').disabled = step === 0;
  $('next').disabled = step === list.length-1;
  const [layer, service, api, payload, gate] = list[step];
  $('current').innerHTML = `<p>第 ${index+1} / ${list.length} 步 · ${layer}</p><h3>${service}</h3>
    <code>${api}</code><dl>${field('传递字段',payload)}${field('安全与落库',gate)}</dl>`;
  [...$('steps').children].forEach((li,i) => li.firstChild.setAttribute('aria-current', i === index ? 'step' : 'false'));
}
function showStory(index) {
  pause();
  story = index;
  $('story').textContent = chains[story].name;
  [...$('catalog').children].forEach((button,i) => button.setAttribute('aria-pressed', i === story));
  $('steps').innerHTML = chains[story].steps.map(([layer, service], i) =>
    `<li><button><b>${number(i)}</b><span>${layer}</span>${service}</button></li>`).join('');
  [...$('steps').children].forEach((li,i) => li.firstChild.onclick = () => { pause(); showStep(i); });
  showStep(0);
}
chains.forEach(({name},i) => {
  const button = document.createElement('button');
  button.innerHTML = `<b>${number(i)}</b>${name}`;
  button.onclick = () => {
    showStory(i);
    if (mobile.matches) $('reader').scrollIntoView();
  };
  $('catalog').append(button);
});
$('prev').onclick = () => { pause(); showStep(step-1); };
$('next').onclick = () => { pause(); showStep(step+1); };
$('play').onclick = () => {
  if (timer) return pause();
  if (step === chains[story].steps.length-1) showStep(0);
  $('play').textContent = '暂停';
  timer = setInterval(() => showStep(step+1), 4200);
};

function navigate() {
  pause();
  const hash = ['#dify','#chains','#topology'].includes(location.hash) ? location.hash : '#topology';
  if (hash !== location.hash) history.replaceState(null, '', hash);
  document.querySelectorAll('.tabs a').forEach(a => a.setAttribute('aria-current', a.hash === hash ? 'page' : 'false'));
  dify = hash === '#dify';
  $('map').hidden = hash === '#chains';
  $('walk').hidden = !$('map').hidden;
  if ($('map').hidden) showStory(story);
  else renderMap();
  window.scrollTo(0,0);
}
window.addEventListener('hashchange', navigate);
document.addEventListener('visibilitychange', () => { if (document.hidden) pause(); });
navigate();
