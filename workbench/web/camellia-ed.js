// A timed overlay for the Rinze film's edSequence. Stateless for scrubbing and parallel render.
const sat=x=>Math.max(0,Math.min(1,x)),ease=x=>.5-.5*Math.cos(Math.PI*sat(x));
function windowAt(t,a,b,f=.8){return Math.min(ease((t-a)/f),ease((b-t)/f))}
function rect(c,x,y,w,h,fill){c.fillStyle=fill;c.fillRect(x,y,w,h)}
function label(c,text,x,y,size,color,align='left',face='"STSong","SimSun",serif',track=0){
 c.save();c.fillStyle=color;c.textAlign=align;c.font=size+'px '+face;c.textBaseline='middle';
 if(track)c.letterSpacing=track+'px';
 c.fillText(text,x,y);c.restore();
}
function petal(c,t,i){
 const s=(i*7%17)/17, y=((t*(20+s*34)+i*379)%1370)-148,
 x=(i*311+60*t)%2150-155+50*Math.sin(t*.54+i);
 c.save();c.translate(x,y);c.rotate(i+Math.sin(i+t*.85)+t*.32);
 c.scale((.7+s)*Math.cos(i+t*.72),.4+s);
 c.beginPath();c.moveTo(-9,0);c.bezierCurveTo(4,-16,21,-4,6,4);c.bezierCurveTo(2,7,-5,6,-9,0);
 c.fillStyle=i%7?'rgba(255,251,241,.68)':'rgba(207,84,90,.54)';c.fill();c.restore();
}
function thread(c,t,d,strength){
 c.save();c.translate(960,540);c.scale(d,1);
 const pull=ease((t-96.23)/.92), knot=ease((t-91.65)/4.6),hang=Math.cos(t*.76+d)*22;
 const y=260*(1-knot)+hang*(1-pull);
 c.beginPath();
 c.moveTo(-1100,-288+hang);
 c.bezierCurveTo(-720,100+y,-498,425-y,-290-130*pull,85);
 c.bezierCurveTo(-90-190*pull,-126+y,85,134-y,12,2);
 if(knot>0){
   c.bezierCurveTo(-290*knot,-266*knot,-400*knot,-18*knot,0,2);
   c.bezierCurveTo(100*knot,4+80*knot,-150*knot,120*knot,(-180-128*pull)*knot,(224-140*pull)*knot);
 }
 c.globalAlpha*=strength;c.lineCap='round';c.lineJoin='round';
 c.strokeStyle=d===1?'#b83247':'#5dabc9';c.lineWidth=6;c.stroke();
 c.strokeStyle=d===1?'#fa9b8c':'#e2f9f9';c.lineWidth=1.5;c.stroke();
 c.restore();
}
const credits=[
 ['出演','杜野凛世','制作人'],
 ['放课后 CLIMAX GIRLS','小宫果穗　园田智代子','西城树里　有栖川夏叶'],
 ['宿舍与事务所','月冈恋钟　白濑咲耶','桑山千雪　铃木羽那'],
 ['同行','田中摩美美　芹泽朝日','七草叶月'],
 ['杜野家','父亲　母亲　姐姐','鸟取　冬日']
];
export async function drawCamellia(c,t,seq,load){
 const opt=seq.camellia;
 if(t>81)t-=3.4*ease((t-81)/9);
 const image=key=>load(opt[key],'camellia.'+key);
 c.save();
 if(t<11){
  const a=windowAt(t,.9,10.8,1.3);
  c.save();c.globalAlpha=a;
  const g=c.createLinearGradient(0,0,0,1080);g.addColorStop(0,'#13284400');g.addColorStop(1,'#0b233ddf');
  rect(c,0,0,1920,1080,g);
  label(c,'蝶々結び',152,744,95,'#fff6e4','left','"STKaiti","KaiTi",serif',16);
  label(c,'Aimer',162,849,40,'#fff6e4','left','Georgia,serif',9);
  rect(c,160,805,362,1.5,'#edc49d');c.restore();
 }
 if(t>10&&t<45.4){
  const a=windowAt(t,10,45.4,1.15);
  const local=(t-10)/7.08,idx=Math.min(4,Math.floor(local)),f=local-idx;
  c.save();c.globalAlpha=a;
  const back=c.createLinearGradient(0,0,1560,1080);back.addColorStop(0,'#ecf4f1');back.addColorStop(1,'#b5d8e5');
  rect(c,0,0,1920,1080,back);
  rect(c,123,165,1.4,730,'#87afb9');rect(c,132,165,1,730,'#87afb9');
  c.save();c.beginPath();c.rect(0,180,740,710);c.clip();
  for(let i=0;i<credits.length;i++){
   const y=503+(i-local+.52)*483;
   const opacity=sat(1.18-Math.abs(y-500)/375);
   if(opacity<=0)continue;
   c.globalAlpha=a*opacity;
   label(c,credits[i][0],206,y-77,31,'#995763','left','Georgia,"SimSun",serif',3);
   label(c,credits[i][1],202,y+7,47,'#193544');
   label(c,credits[i][2],202,y+85,47,'#193544');
  }
  c.restore();
  for(const j of [idx-1,idx]){
   if(j<0)continue;
   const p=local-j, pic=await image('photo'+j);
   c.save();c.translate(1253+241*(1-ease(p*4)),519-30*sat(p));
   c.rotate([-.045,.038,-.021,.026,-.032][j]-.035*(1-ease(p*4)));
   c.globalAlpha*=ease(p*4);
   c.shadowColor='rgba(20,53,64,.28)';c.shadowBlur=24;c.shadowOffsetY=13;
   rect(c,-551,-337,1102,732,'#fffcf6');c.shadowColor='transparent';
   c.drawImage(pic,-524,-311,1048,590);
   label(c,['借书','指尖','手帕','雨廊','来信'][j],0,337,42,'#526173','center','"STKaiti","KaiTi",serif',10);
   c.restore();
  }
  c.restore();
 }
 for(const [i,word] of ['含苞','微绽','悬枝','破寒','常咲'].entries()){
  const a=windowAt(t,44.5+4.38*i,49+4.38*i,.85);
  if(a>0){c.save();c.globalAlpha=a;label(c,word,411,544,111,'#254359','center','"STKaiti","KaiTi",serif',22);c.restore()}
 }
 if(t>81&&t<92){
  const fade=1-ease((t-84.8)/5.5);
  c.save();c.globalAlpha=.22*fade;c.strokeStyle='#152a47';c.lineWidth=14;
  for(let j=0;j<13;j++){c.beginPath();c.moveTo(j*175-130,0);c.lineTo(j*175+55+Math.sin(j*33)*400*(1-fade),1080);c.stroke()}
  c.restore();
 }
 const snow=.23*windowAt(t,0,10)+.55*windowAt(t,41,69)+windowAt(t,84,110,4)+.5*windowAt(t,120,142,3);
 if(snow>0){c.save();c.globalAlpha=snow;for(let i=0;i<70;i++)petal(c,t,i);c.restore()}
 const r=windowAt(t,1,10.8,2)+windowAt(t,90.5,104.2,2);
 if(r>0){c.save();
   if(t>90){
    const k=windowAt(t,92.6,101.4,1.55);
    c.globalAlpha=k*.77;rect(c,0,0,1920,1080,'#f6f0df');
    c.globalAlpha=1;
    const a=windowAt(t,91.87,96.19,.46),b=windowAt(t,96.2,102.9,.55);
    c.save();c.globalAlpha=Math.max(a,b);
    label(c,a>b?'結ばれたんじゃなく　結んだんだ':'二人で「せーの」で引っ張ったんだ',960,824,51,'#172c45','center','"Yu Mincho","MS Mincho","SimSun",serif',3);
    label(c,a>b?'是我们亲手，系起了这个结。':'两个人喊着「一、二」，一起拉紧。',960,902,38,'#243954','center');
    c.restore();
   }else{c.translate(0,300);c.scale(1,.6)}
   thread(c,t,1,r);thread(c,t,-1,r);c.restore();
 }
 if(t>=109&&t<123){
  c.save();c.globalAlpha=windowAt(t,109,122.8,1.3);
  const g=c.createLinearGradient(0,0,0,1080);g.addColorStop(0,'#18354a00');g.addColorStop(.98,'#0d253dc7');rect(c,0,0,1920,1080,g);
  label(c,'台本   Antigravity Neon     /     演出   Codex',960,828,38,'#fff8ed','center');
  label(c,'Irodori-TTS    ·    Fish Audio    ·    Spine    ·    SC Studio',960,897,31,'#e1f1f8','center','Georgia,serif',2);
  c.restore();
 }
 if(t>=125){
  const f=ease((t-125)/4.75);c.save();c.globalAlpha=f;
  rect(c,0,0,1920,1080,'#f3efe6');
  const im=await image('last');c.translate(960,481+36*(1-f));c.rotate(-.034*f);
  c.shadowColor='#34281642';c.shadowBlur=38;c.shadowOffsetY=10;
  rect(c,-658,-393,1316,786,'#fffdf7');c.shadowColor='transparent';
  c.drawImage(im,-632,-368,1264,711);c.restore();
  c.save();c.globalAlpha=ease((t-129)/2);
  label(c,'Fin.  —  結ばれたんじゃなく、結んだんだ',1740,951,41,'#283c4a','right','"Yu Mincho","STKaiti",serif',2);c.restore();
 }
 if(t<1.3){c.globalAlpha=1-ease(t/1.3);rect(c,0,0,1920,1080,'#0c1c29')}
 c.restore();
}

