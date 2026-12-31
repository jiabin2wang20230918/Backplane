var Y=`common.cancel
common.copy
ios.hub.address.field
web.clone.copied
web.pair.approve.in
web.pair.approved
web.pair.cancelled
web.pair.code
web.pair.denied
web.pair.expired
web.pair.failed
web.pair.name
web.pair.nocode
web.pair.ratelimited
web.pair.request
web.pair.requesting
web.pair.subtitle
web.pair.unreachable`.split(`
`),_={};for(let[t,n]of Object.entries({en:`Cancel
Copy
Hub address
Copied
Approve on desktop or paired phone · expires in {time}
Approved. Opening Backplane…
Cancelled.
Comparison code
Pairing request was denied.
Pairing code expired. Request a new code to try again.
Pairing request failed ({status})
Browser name
Hub did not return a comparison code.
Too many pairing attempts. Wait a moment and try again.
Request pairing
Requesting pairing code…
Pair this browser with your hub. Approve the 6-digit code in Backplane › Settings › Devices.
Could not reach the hub. Check your tailnet connection.`,es:`Cancelar
Copiar
Dirección del hub
Copiado
Aprueba en el escritorio o en un teléfono vinculado · caduca en {time}
Aprobado. Abriendo Backplane…
Cancelado.
Código de comparación
Se rechazó la solicitud de vinculación.
El código de vinculación caducó. Solicita uno nuevo para intentarlo otra vez.
Falló la solicitud de vinculación ({status})
Nombre del navegador
El hub no devolvió un código de comparación.
Demasiados intentos de vinculación. Espera un momento e inténtalo de nuevo.
Solicitar vinculación
Solicitando código de vinculación…
Vincula este navegador con tu hub. Aprueba el código de 6 dígitos en Backplane › Ajustes › Dispositivos.
No se pudo conectar con el hub. Comprueba tu conexión de tailnet.`,ja:`キャンセル
コピー
ハブのアドレス
コピーしました
デスクトップまたはペアリング済みの端末で承認してください · 有効期限 {time}
承認されました。Backplane を開いています…
キャンセルしました。
確認コード
ペアリングのリクエストが拒否されました。
ペアリングコードの有効期限が切れました。新しいコードをリクエストしてください。
ペアリングのリクエストに失敗しました ({status})
ブラウザー名
ハブから確認コードが返されませんでした。
ペアリングの試行回数が多すぎます。しばらく待ってからやり直してください。
ペアリングをリクエスト
ペアリングコードをリクエストしています…
このブラウザーをハブとペアリングします。Backplane › 設定 › デバイス で 6 桁のコードを承認してください。
ハブに接続できませんでした。tailnet の接続を確認してください。`,zh:`取消
复制
Hub 地址
已复制
请在桌面端或已配对手机上确认 · {time} 后过期
已批准。正在打开 Backplane…
已取消。
核对码
配对请求被拒绝。
配对码已过期。请重新申请配对码。
配对请求失败（{status}）
浏览器名称
Hub 未返回核对码。
配对尝试过于频繁，请稍后重试。
请求配对
正在申请配对码…
将此浏览器与 Hub 配对。在 Backplane 的“设置 → 设备”中确认 6 位配对码。
无法连接到 Hub。请检查 Tailscale 网络连接。`})){let s={};n.split(`
`).forEach((o,c)=>{if(o)s[Y[c]]=o}),_[t]=s}function ee(t,n){let s="",o=0;while(o<t.length){let c=t.indexOf("{",o);if(c<0){s+=t.slice(o);break}s+=t.slice(o,c);let d=/^\{([a-zA-Z0-9_.-]+),\s*(plural|select),\s*/.exec(t.slice(c));if(!d){s+="{",o=c+1;continue}let w=d[1],i=c+d[0].length,m=Object.create(null);while(i<t.length&&t[i]!=="}"){while(i<t.length&&/\s/.test(t[i]))i++;if(t[i]==="}")break;let j=i;while(i<t.length&&!/[\s{}]/.test(t[i]))i++;let R=t.slice(j,i);while(i<t.length&&/\s/.test(t[i]))i++;if(t[i]!=="{")break;i++;let L=1,T=i;while(i<t.length&&L>0){if(t[i]==="{")L++;else if(t[i]==="}")L--;if(L>0)i++}if(m[R]=t.slice(T,i),t[i]==="}")i++}if(t[i]==="}")i++;let f=n[w];if(d[2]==="select"){s+=m[String(f)]??m.other??"",o=i;continue}let S=typeof f==="number"?f:Number(f??0),B=m[`=${S}`]??(S===1?m.one:void 0)??m.other??"";s+=B.replace(/#/g,String(S)),o=i}return s}function I(t,n){if(!n)return t;return(/,\s*(plural|select),/.test(t)?ee(t,n):t).replace(/\{([a-zA-Z0-9_.-]+)(?:,\s*number)?\}/g,(o,c)=>Object.prototype.hasOwnProperty.call(n,c)?String(n[c]):o)}var Q=ne();var W=new Map;for(let[t,n]of Object.entries(_.en||{}))if(typeof n==="string"&&!W.has(n))W.set(n,t);function te(t){let n=t.trim().toLowerCase().split(/[-_.@]/,1)[0];return["en","ja","es","zh"].includes(n)?n:""}function ne(t="en",n=typeof navigator>"u"?void 0:navigator){return te(n?.language||n?.languages?.[0]||t)||"en"}function re(){if(typeof document<"u"&&document.documentElement)document.documentElement.lang=Q}re();var oe;function g(t,n,s){let o=typeof t==="number"?(oe??=Object.keys(_.en))[t]:t,d=(_[Q]||_.en||{})[o]??_.en?.[o];if(d==null)return I(n??o,s);return I(d.replace(/\\n/g,`
`).replace(/\\s/g," "),s)}var ie=[[1,26,7,1,[]],[2,44,10,1,[6,18]],[3,70,15,1,[6,22]],[4,100,20,1,[6,26]],[5,134,26,1,[6,30]],[6,172,18,2,[6,34]]],F=new Uint8Array(512),V=new Uint8Array(256);{let t=1;for(let n=0;n<255;n++)if(F[n]=t,V[t]=n,t<<=1,t&256)t^=285;for(let n=255;n<512;n++)F[n]=F[n-255]}function Z(t,n){return t===0||n===0?0:F[V[t]+V[n]]}function se(t){let n=new Uint8Array([1]);for(let s=0;s<t;s++){let o=new Uint8Array(n.length+1),c=F[s];for(let d=0;d<n.length;d++)o[d]^=n[d],o[d+1]^=Z(n[d],c);n=o}return n}function ae(t,n){let s=se(n),o=new Uint8Array(n);for(let c=0;c<t.length;c++){let d=t[c]^o[0];if(o.copyWithin(0,1),o[n-1]=0,d!==0)for(let w=0;w<n;w++)o[w]^=Z(s[w+1],d)}return o}function ce(t){let n=new TextEncoder().encode(t),s=ie.find(([,e,a,r])=>{let b=e-a*r;return Math.ceil((12+n.length*8)/8)<=b});if(!s)return null;let[o,c,d,w,i]=s,m=c-d*w,f=[],S=(e,a)=>{for(let r=a-1;r>=0;r--)f.push(e>>>r&1)};S(4,4),S(n.length,8);for(let e of n)S(e,8);for(let e=0;e<4&&f.length<m*8;e++)f.push(0);while(f.length%8!==0)f.push(0);let B=new Uint8Array(m);for(let e=0;e<f.length/8;e++){let a=0;for(let r=0;r<8;r++)a=a<<1|f[e*8+r];B[e]=a}let j=[236,17];for(let e=f.length/8,a=0;e<m;e++,a^=1)B[e]=j[a];let R=m/w,L=[],T=[];for(let e=0;e<w;e++){let a=B.subarray(e*R,(e+1)*R);L.push(a),T.push(ae(a,d))}let C=[];for(let e=0;e<R;e++)for(let a of L)C.push(a[e]);for(let e=0;e<d;e++)for(let a of T)C.push(a[e]);let u=o*4+17,D=new Uint8Array(u*u),E=new Uint8Array(u*u),h=(e,a,r)=>{if(e<0||a<0||e>=u||a>=u)return;D[e*u+a]=r?1:0,E[e*u+a]=1},M=(e,a)=>{for(let r=-1;r<=7;r++)for(let b=-1;b<=7;b++){let N=e+r,p=a+b,l=r>=0&&r<=6&&b>=0&&b<=6&&(r===0||r===6||b===0||b===6||r>=2&&r<=4&&b>=2&&b<=4);h(N,p,l)}};M(0,0),M(0,u-7),M(u-7,0);for(let e=8;e<u-8;e++)h(6,e,e%2===0),h(e,6,e%2===0);for(let e of i)for(let a of i){if(E[e*u+a])continue;for(let r=-2;r<=2;r++)for(let b=-2;b<=2;b++){let N=Math.max(Math.abs(r),Math.abs(b))!==1;h(e+r,a+b,N)}}for(let e=0;e<=8;e++){if(!E[8*u+e])h(8,e,!1);if(!E[e*u+8])h(e,8,!1)}for(let e=u-8;e<u;e++)h(8,e,!1),h(e,8,!1);h(u-8,8,!0);let k=0,U=C.length*8;for(let e=u-1;e>=1;e-=2){if(e===6)e=5;let a=(e+1&2)===0;for(let r=0;r<u;r++){let b=a?u-1-r:r;for(let N=0;N<2;N++){let p=e-N;if(E[b*u+p])continue;let v=0;if(k<U)v=C[k>>>3]>>>7-(k&7)&1,k++;let l=(b+p&1)===0?v^1:v;D[b*u+p]=l}}}let P=30660;for(let e=0;e<=5;e++)h(8,e,(P>>>14-e&1)===1);h(8,7,(P>>>8&1)===1),h(8,8,(P>>>7&1)===1),h(7,8,(P>>>6&1)===1);for(let e=0;e<=5;e++)h(5-e,8,(P>>>5-e&1)===1);for(let e=0;e<8;e++)h(8,u-1-e,(P>>>e&1)===1);for(let e=0;e<7;e++)h(u-7+e,8,(P>>>14-e&1)===1);return{size:u,modules:D}}function J(t){let n=ce(t);if(!n)return null;let s=2,o=n.size+s*2,c=document.createElementNS("http://www.w3.org/2000/svg","svg");c.setAttribute("viewBox",`0 0 ${o} ${o}`),c.setAttribute("role","img"),c.setAttribute("aria-label",`QR code for ${t}`),c.setAttribute("shape-rendering","crispEdges"),c.classList.add("bp-qr-svg");let d=document.createElementNS("http://www.w3.org/2000/svg","rect");d.setAttribute("width",String(o)),d.setAttribute("height",String(o)),d.setAttribute("fill","#ffffff"),c.appendChild(d);let w="";for(let m=0;m<n.size;m++)for(let f=0;f<n.size;f++)if(n.modules[m*n.size+f])w+=`M${f+s},${m+s}h1v1h-1z`;let i=document.createElementNS("http://www.w3.org/2000/svg","path");return i.setAttribute("d",w),i.setAttribute("fill","#000000"),c.appendChild(i),c}function K(){let t=navigator.userAgent||"",n=t.includes("Firefox")?"Firefox":t.includes("Edg/")?"Edge":t.includes("Chrome")?"Chrome":t.includes("Safari")?"Safari":"Browser",s=t.includes("iPhone")?"iPhone":t.includes("iPad")?"iPad":t.includes("Android")?"Android":t.includes("Mac OS")?"macOS":t.includes("Windows")?"Windows":t.includes("Linux")?"Linux":"";return s?`${n} on ${s}`:n}function le(t){let n=t.replace(/\s+/g,"");if(n.length===6)return`${n.slice(0,3)} ${n.slice(3)}`;return n}function de(t){let n=Math.max(0,Math.ceil(t/1000)),s=Math.floor(n/60),o=n%60;return`${s}:${String(o).padStart(2,"0")}`}function X(){let t=document.getElementById("pair-root");if(!t)return;try{if(localStorage.getItem("bp.theme")==="light")document.documentElement.classList.add("light")}catch{}let n=document.createElement("main");n.className="bp-pair-card",n.setAttribute("data-testid","pair-card");let s=document.createElement("div");s.className="bp-pair-brand";let o=document.createElement("img");o.src="/assets/favicon.svg",o.alt="Backplane",o.className="bp-pair-logo";let c=document.createElement("span");c.className="bp-pair-title",c.textContent="Backplane",s.append(o,c);let d=document.createElement("p");d.className="bp-pair-sub",d.textContent=g(16,void 0);let w=document.createElement("form");w.className="bp-pair-form";let i=document.createElement("label");i.className="bp-pair-label",i.htmlFor="bp-device-name",i.textContent=g(11);let m=document.createElement("input");m.id="bp-device-name",m.type="text",m.maxLength=64,m.autocomplete="off",m.className="bp-input",m.value=K(),m.setAttribute("data-testid","pair-name");let f=document.createElement("button");f.type="submit",f.className="primary bp-pair-btn",f.textContent=g(14),f.setAttribute("data-testid","pair-request-btn"),w.append(i,m,f);let S=document.createElement("div");S.className="bp-pair-pending bp-hidden",S.setAttribute("data-testid","pair-pending");let B=document.createElement("div");B.className="bp-pair-code-label",B.textContent=g(7);let j=document.createElement("div");j.className="bp-pair-code",j.setAttribute("data-testid","pair-code");let R=document.createElement("div");R.className="bp-pair-meta";let L=document.createElement("div");L.className="bp-pair-actions";let T=document.createElement("button");T.type="button",T.textContent=g(0),L.append(T),S.append(B,j,R,L);let C=document.createElement("div");C.className="bp-pair-status",C.setAttribute("role","status"),C.setAttribute("data-testid","pair-status");let u=document.createElement("div");u.className="bp-pair-addr bp-hidden";let D=(p)=>{let v=p.trim();if(!v)return;let l=v.startsWith("https://")?v:`https://${v}`;if(!l.startsWith("https://")||l.length<=8)return;let A=document.createElement("div");A.className="bp-pair-addr-meta";let y=document.createElement("div");y.className="bp-pair-code-label",y.textContent=g(2);let x=document.createElement("code");x.className="bp-pair-addr-url",x.textContent=l,x.setAttribute("data-testid","pair-address");let O=document.createElement("button");O.type="button",O.className="bp-pair-copy";let z=g(1);O.textContent=z,O.addEventListener("click",()=>{navigator.clipboard?.writeText(l).then(()=>{O.textContent=g(3),window.setTimeout(()=>{O.textContent=z},1200)}).catch(()=>{})}),A.append(y,x,O);let q=document.createDocumentFragment();q.appendChild(A);let H=J(l);if(H){let G=document.createElement("div");G.className="bp-pair-qr",G.setAttribute("data-testid","pair-qr"),G.appendChild(H),q.appendChild(G)}u.replaceChildren(q),u.classList.remove("bp-hidden")};fetch("/auth/web/info",{credentials:"same-origin"}).then(async(p)=>{if(!p.ok)return;let v=await p.json();if(typeof v.address==="string")D(v.address)}).catch(()=>{}),n.append(s,d,w,S,C,u),t.appendChild(n);let E=null,h=null,M=null,k=0,U=0,P=150,e=1000;function a(){if(k++,M)M.abort(),M=null;if(E!==null)window.clearTimeout(E),E=null;if(h!==null)window.clearInterval(h),h=null}function r(p="",v=!1){a(),w.classList.remove("bp-hidden"),S.classList.add("bp-hidden"),f.disabled=!1,C.textContent=p,C.className=v?"bp-pair-status bp-bad":"bp-pair-status"}function b(){let p=U-Date.now();if(p<=0){r(g(9),!0);return}R.textContent=g(4,void 0,{time:de(p)})}async function N(p){if(p!==k)return;if(U>0&&Date.now()>=U){r(g(9),!0);return}let v=new AbortController;M=v;try{let l=await fetch("/auth/web/poll",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:"{}",signal:v.signal});if(p!==k)return;if(e=1000,l.status===202){E=window.setTimeout(()=>{N(p)},150);return}if(l.status===200||l.status===204){let y={};if(l.status===200)try{y=await l.json()}catch{}if(p!==k)return;let x=(y.state||y.status||"").toLowerCase();if(l.status===204||y.approved===!0||x==="approved"||x==="ok"){a(),C.textContent=g(5),C.className="bp-pair-status bp-ok",window.location.replace("/");return}if(x==="denied"||x==="rejected"){r(g(8),!0);return}if(x==="expired"){r(g(9),!0);return}E=window.setTimeout(()=>{N(p)},150);return}if(l.status===429){let y=Number(l.headers.get("Retry-After")||"5"),x=Math.max(2000,(Number.isFinite(y)?y:5)*1000);E=window.setTimeout(()=>{N(p)},x);return}if(l.status===401||l.status===403||l.status===404||l.status===410){let y="";try{let x=await l.json();y=(x.state||x.status||x.error||"").toLowerCase()}catch{}if(p!==k)return;if(y==="denied"||y==="rejected"||l.status===403)r(g(8),!0);else r(g(9),!0);return}let A=e;e=Math.min(1e4,Math.round(e*1.8)),E=window.setTimeout(()=>{N(p)},A)}catch{if(p!==k)return;let l=e;e=Math.min(1e4,Math.round(e*1.8)),E=window.setTimeout(()=>{N(p)},l)}finally{if(M===v)M=null}}T.addEventListener("click",()=>{r(g(6))}),w.addEventListener("submit",async(p)=>{p.preventDefault();let v=m.value.trim()||K();f.disabled=!0,C.textContent=g(15),C.className="bp-pair-status";try{let l=await fetch("/auth/web/request",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify({name:v})});if(!l.ok){let z=g(10,void 0,{status:l.status});try{let q=await l.json();if(q.error)z=q.error}catch{}if(l.status===429)z=g(13);r(z,!0);return}let A=await l.json(),y=A.code||A.checkCode||"";if(!y){r(g(12),!0);return}let x=Date.now();U=A.expiresAt?A.expiresAt<10000000000?A.expiresAt*1000:A.expiresAt:x+(A.expiresIn?A.expiresIn*1000:120000),a();let O=k;e=1000,P=A.pollMs&&A.pollMs>=100?A.pollMs:150,j.textContent=le(y),w.classList.add("bp-hidden"),S.classList.remove("bp-hidden"),C.textContent="",b(),h=window.setInterval(b,1000),E=window.setTimeout(()=>{N(O)},P)}catch{r(g(17),!0)}})}if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",X);else X();
