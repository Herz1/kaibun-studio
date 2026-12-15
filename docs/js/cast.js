// 出场角色：台本里的写法、中文名、别名、组合和代表色。
const R = (id, name, zh, alias, unit, color) => ({ id, name, zh, alias, unit, color });

export const UNITS = {
  star: 'illumination STARS', antica: "L'Antica", climax: '放課後クライマックスガールズ', alstro: 'アルストロメリア',
  stray: 'Straylight', noctchill: 'noctchill', shhis: 'SHHis', cometik: 'CoMETIK', office: '283 プロ',
};

export const CAST = [
  R('mano', '真乃', '真乃', ['櫻木真乃', '樱木真乃'], 'star', '#ffbad6'),
  R('hiori', '灯織', '灯织', ['風野灯織', '风野灯织'], 'star', '#144384'),
  R('meguru', 'めぐる', '巡', ['八宮めぐる', '八宫巡'], 'star', '#ffe012'),
  R('kogane', '恋鐘', '恋钟', ['月岡恋鐘', '月冈恋钟'], 'antica', '#f84cad'),
  R('mamimi', '摩美々', '摩美美', ['田中摩美々', '田中摩美美'], 'antica', '#a846fb'),
  R('sakuya', '咲耶', '咲耶', ['白瀬咲耶', '白濑咲耶'], 'antica', '#006047'),
  R('yuika', '結華', '结华', ['三峰結華', '三峰结华'], 'antica', '#3b91c4'),
  R('kiriko', '霧子', '雾子', ['幽谷霧子', '幽谷雾子'], 'antica', '#d9f2ff'),
  R('kaho', '果穂', '果穗', ['小宮果穂', '小宫果穗'], 'climax', '#e5461c'),
  R('chiyoko', '智代子', '智代子', ['園田智代子', '园田智代子'], 'climax', '#f93b90'),
  R('juri', '樹里', '树里', ['西城樹里', '西城树里'], 'climax', '#ffc602'),
  R('rinze', '凛世', '凛世', ['杜野凛世'], 'climax', '#89c3eb'),
  R('natsuha', '夏葉', '夏叶', ['有栖川夏葉', '有栖川夏叶'], 'climax', '#90e667'),
  R('amana', '甘奈', '甘奈', ['大崎甘奈'], 'alstro', '#f54275'),
  R('tenka', '甜花', '甜花', ['大崎甜花'], 'alstro', '#e75bec'),
  R('chiyuki', '千雪', '千雪', ['桑山千雪'], 'alstro', '#e9e3dc'),
  R('asahi', 'あさひ', '朝日', ['芹沢あさひ', '芹泽朝日'], 'stray', '#f30100'),
  R('fuyuko', '冬優子', '冬优子', ['黛冬優子', '黛冬优子'], 'stray', '#5ce626'),
  R('mei', '愛依', '爱依', ['和泉愛依', '和泉爱依'], 'stray', '#ff00ff'),
  R('toru', '透', '透', ['浅倉透', '浅仓透'], 'noctchill', '#50d0d0'),
  R('madoka', '円香', '圆香', ['樋口円香', '樋口圆香'], 'noctchill', '#be1e3e'),
  R('koito', '小糸', '小糸', ['福丸小糸'], 'noctchill', '#7967c3'),
  R('hinana', '雛菜', '雏菜', ['市川雛菜', '市川雏菜'], 'noctchill', '#ffc639'),
  R('nichika', 'にちか', '日花', ['七草にちか', '七草日花'], 'shhis', '#a6ceb6'),
  R('mikoto', '美琴', '美琴', ['緋田美琴', '绯田美琴'], 'shhis', '#760f10'),
  R('luca', 'ルカ', '路加', ['斑鳩ルカ', '斑鸠路加'], 'cometik', '#5a3a30'),
  R('hana', '羽那', '羽那', ['鈴木羽那', '铃木羽那'], 'cometik', '#e0b5d3'),
  R('haruki', 'はるき', '阳希', ['郁田はるき', '郁田阳希'], 'cometik', '#ead7a4'),
  R('hazuki', 'はづき', '叶月', ['七草はづき', '七草叶月', 'はづきさん'], 'office', '#c3d825'),
  R('producer', 'P', '制作人', ['プロデューサー', '制作人', 'Ｐ'], 'office', '#7d93ab'),
];

const index = new Map();
for (const c of CAST) for (const n of [c.id, c.name, c.zh, ...c.alias]) index.set(n.toLowerCase(), c);
export const find = name => index.get(String(name || '').trim().toLowerCase()) || null;

// 不在名单里的说话人（店员、路人……）按名字给一个固定颜色
const extras = new Map();
export function cast(name) {
  const known = find(name);
  if (known) return known;
  if (!extras.has(name)) {
    let h = 7;
    for (const ch of String(name)) h = (h * 31 + ch.codePointAt(0)) >>> 0;
    extras.set(name, { id: 'x-' + h.toString(36), name, zh: name || '？', alias: [], unit: 'guest', color: ['#8fb4c9', '#c9a58f', '#a9b98a', '#b49cc4', '#c7b56f'][h % 5] });
  }
  return extras.get(name);
}
