// La cámara del móvil: foto del tique, esquinas (se buscan solas y se pueden mover) y enderezado
// en el propio móvil antes de subirlo. Así el OCR recibe un papel recto y recortado.
import { h, icono, aviso } from "./util.js";

let abierta = null;

export async function abrirCamara() {
  if (abierta) return;
  const { subirArchivos } = await import("./gastos.js");
  const lote = [];
  let flujo = null;

  const escena = h("div.camara-escena");
  const contador = h("div.miniaturas");
  const cerrarBoton = h("button.boton.boton-fantasma", { type: "button", onclick: () => cerrar() }, icono("cerrar"), "Cerrar");
  const listo = h("button.boton.boton-principal", { type: "button", hidden: true, onclick: () => enviar() });
  const cabeza = h("div.camara-cabeza", null, cerrarBoton, contador);
  const pie = h("div.camara-pie");
  const raiz = h("div.camara", { role: "dialog", "aria-modal": "true", "aria-label": "Fotografiar un gasto" }, cabeza, escena, pie);
  document.body.append(raiz);
  document.body.style.overflow = "hidden";
  abierta = raiz;
  const alTeclado = (e) => { if (e.key === "Escape") cerrar(); };
  document.addEventListener("keydown", alTeclado);

  const galeria = h("input", { type: "file", accept: "image/*", hidden: true, onchange: async () => {
    const f = galeria.files[0];
    galeria.value = "";
    if (!f) return;
    // las HEIC del iPhone no se pueden recortar en todos los navegadores: se suben tal cual y las convierte el servidor
    if (/hei[cf]/i.test(f.type) || /\.hei[cf]$/i.test(f.name)) {
      cerrar();
      await subirArchivos([f]);
      return;
    }
    recortar(await cargarImagen(f));
  } });
  raiz.append(galeria);

  function cerrar() {
    pararVideo();
    raiz.remove();
    document.body.style.overflow = "";
    document.removeEventListener("keydown", alTeclado);
    abierta = null;
  }
  function pararVideo() {
    flujo?.getTracks().forEach((t) => t.stop());
    flujo = null;
  }
  function pintarLote() {
    contador.replaceChildren(...lote.map((b) => h("img", { src: URL.createObjectURL(b), alt: "" })));
    listo.hidden = !lote.length;
    listo.textContent = lote.length === 1 ? "Leer 1 foto" : `Leer ${lote.length} fotos`;
  }
  async function enviar() {
    const archivos = lote.map((b, i) => new File([b], `foto-${new Date().toISOString().slice(0, 16).replace(/[:T]/g, "-")}-${i + 1}.jpg`, { type: "image/jpeg" }));
    cerrar();
    await subirArchivos(archivos);
  }

  // — 1. disparar —
  async function enVivo() {
    pintarLote();
    pie.replaceChildren(
      h("button.boton.boton-suave", { type: "button", onclick: () => galeria.click() }, "Galería"),
      h("button.disparador", { type: "button", "aria-label": "Hacer la foto", onclick: disparar }),
      listo);
    if (!navigator.mediaDevices?.getUserMedia) return sinCamara();
    try {
      flujo = flujo || await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" }, width: { ideal: 2560 }, height: { ideal: 1920 } }, audio: false });
    } catch {
      return sinCamara();
    }
    const video = h("video", { autoplay: true, playsInline: true, muted: true });
    video.srcObject = flujo;
    escena.replaceChildren(video, h("div.camara-guia", { "aria-hidden": "true" }), h("p.camara-ayuda", null, "Encaja el tique en el recuadro, con buena luz"));
    await video.play().catch(() => {});
    escena.dataset.video = "1";
    disparar.video = video;
  }
  function sinCamara() {
    escena.replaceChildren(h("div", { style: { "text-align": "center", padding: "24px" } },
      h("p", null, "No se puede usar la cámara aquí."), h("p", { style: { opacity: ".7", "font-size": "var(--t-s)" } }, "Elige la foto de la galería o súbela desde el ordenador.")));
    pie.replaceChildren(h("button.boton.boton-principal", { type: "button", onclick: () => galeria.click() }, "Elegir una foto"), listo);
  }
  function disparar() {
    const v = disparar.video;
    if (!v?.videoWidth) return;
    const lienzo = document.createElement("canvas");
    lienzo.width = v.videoWidth;
    lienzo.height = v.videoHeight;
    lienzo.getContext("2d").drawImage(v, 0, 0);
    recortar(lienzo);
  }

  // — 2. esquinas —
  function recortar(origen) {
    const W = origen.width, H = origen.height;
    const esquinas = buscarPapel(origen);
    const lienzo = document.createElement("canvas");
    const caja = h("div.recorte");
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    const poli = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
    poli.setAttribute("fill", "rgba(224,138,95,.12)");
    poli.setAttribute("stroke", "#e08a5f");
    poli.setAttribute("stroke-width", "2");
    svg.append(poli);
    const asas = esquinas.map((_, i) => h("div.esquina", { role: "slider", tabindex: 0, "aria-label": ["Esquina superior izquierda", "Esquina superior derecha", "Esquina inferior derecha", "Esquina inferior izquierda"][i] }));
    caja.append(lienzo, svg, ...asas);
    escena.replaceChildren(caja, h("p.camara-ayuda", null, "Arrastra las esquinas hasta los bordes del papel"));
    escena.dataset.video = "";

    const ajustar = () => {
      const max = { w: escena.clientWidth - 32, h: escena.clientHeight - 32 };
      const k = Math.min(max.w / W, max.h / H, 1);
      lienzo.width = Math.round(W * k);
      lienzo.height = Math.round(H * k);
      lienzo.style.width = `${lienzo.width}px`;
      lienzo.style.height = `${lienzo.height}px`;
      lienzo.getContext("2d").drawImage(origen, 0, 0, lienzo.width, lienzo.height);
      caja.style.width = `${lienzo.width}px`;
      caja.style.height = `${lienzo.height}px`;
      pintar();
    };
    const pintar = () => {
      const sx = lienzo.width / W, sy = lienzo.height / H;
      poli.setAttribute("points", esquinas.map(([x, y]) => `${x * sx},${y * sy}`).join(" "));
      asas.forEach((a, i) => { a.style.left = `${esquinas[i][0] * sx}px`; a.style.top = `${esquinas[i][1] * sy}px`; });
    };
    asas.forEach((a, i) => {
      a.addEventListener("pointerdown", (e) => {
        a.setPointerCapture(e.pointerId);
        const mover = (ev) => {
          const r = lienzo.getBoundingClientRect();
          esquinas[i] = [Math.max(0, Math.min(W, (ev.clientX - r.left) / r.width * W)), Math.max(0, Math.min(H, (ev.clientY - r.top) / r.height * H))];
          pintar();
        };
        const soltar = () => { a.removeEventListener("pointermove", mover); a.removeEventListener("pointerup", soltar); };
        a.addEventListener("pointermove", mover);
        a.addEventListener("pointerup", soltar);
      });
      a.addEventListener("keydown", (e) => {
        const paso = W / 100;
        const d = { ArrowLeft: [-paso, 0], ArrowRight: [paso, 0], ArrowUp: [0, -paso], ArrowDown: [0, paso] }[e.key];
        if (!d) return;
        e.preventDefault();
        esquinas[i] = [Math.max(0, Math.min(W, esquinas[i][0] + d[0])), Math.max(0, Math.min(H, esquinas[i][1] + d[1]))];
        pintar();
      });
    });
    requestAnimationFrame(ajustar);
    window.addEventListener("resize", ajustar, { once: true });

    pie.replaceChildren(
      h("button.boton.boton-suave", { type: "button", onclick: () => enVivo() }, "Repetir"),
      h("button.boton.boton-principal", { type: "button", onclick: async (e) => {
        e.currentTarget.disabled = true;
        const blob = await enderezar(origen, esquinas);
        lote.push(blob);
        aviso(lote.length === 1 ? "Foto lista. Haz otra o pulsa «Leer»." : `${lote.length} fotos listas.`);
        enVivo();
      } }, icono("hecho"), "Usar foto"));
  }

  enVivo();
}

function cargarImagen(archivo) {
  return new Promise((ok, mal) => {
    const img = new Image();
    img.onload = () => {
      const c = document.createElement("canvas");
      const k = Math.min(1, 3000 / Math.max(img.naturalWidth, img.naturalHeight));
      c.width = Math.round(img.naturalWidth * k);
      c.height = Math.round(img.naturalHeight * k);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(img.src);
      ok(c);
    };
    img.onerror = () => mal(new Error("No se ha podido abrir la imagen."));
    img.src = URL.createObjectURL(archivo);
  });
}

/** Busca el papel: la mancha clara más grande (Otsu sobre una copia pequeña) y sus cuatro puntas. */
export function buscarPapel(origen) {
  const W = origen.width, H = origen.height;
  const k = 240 / Math.max(W, H);
  const w = Math.max(8, Math.round(W * k)), hh = Math.max(8, Math.round(H * k));
  const c = document.createElement("canvas");
  c.width = w; c.height = hh;
  const ctx = c.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(origen, 0, 0, w, hh);
  const px = ctx.getImageData(0, 0, w, hh).data;
  const lum = new Float32Array(w * hh);
  const hist = new Array(256).fill(0);
  for (let i = 0; i < w * hh; i++) {
    const l = 0.299 * px[i * 4] + 0.587 * px[i * 4 + 1] + 0.114 * px[i * 4 + 2];
    lum[i] = l;
    hist[Math.min(255, l | 0)]++;
  }
  // umbral de Otsu
  const total = w * hh;
  let suma = 0;
  for (let i = 0; i < 256; i++) suma += i * hist[i];
  let sB = 0, wB = 0, mejor = 0, umbral = 128;
  for (let t = 0; t < 256; t++) {
    wB += hist[t];
    if (!wB) continue;
    const wF = total - wB;
    if (!wF) break;
    sB += t * hist[t];
    const mB = sB / wB, mF = (suma - sB) / wF;
    const entre = wB * wF * (mB - mF) ** 2;
    if (entre > mejor) { mejor = entre; umbral = t; }
  }
  // la mancha clara más grande
  const visto = new Uint8Array(w * hh);
  let mayor = null;
  for (let i = 0; i < w * hh; i++) {
    if (visto[i] || lum[i] <= umbral) continue;
    const pila = [i];
    visto[i] = 1;
    const puntos = [];
    while (pila.length) {
      const p = pila.pop();
      puntos.push(p);
      const x = p % w, y = (p / w) | 0;
      for (const q of [x > 0 ? p - 1 : -1, x < w - 1 ? p + 1 : -1, y > 0 ? p - w : -1, y < hh - 1 ? p + w : -1]) {
        if (q >= 0 && !visto[q] && lum[q] > umbral) { visto[q] = 1; pila.push(q); }
      }
    }
    if (!mayor || puntos.length > mayor.length) mayor = puntos;
  }
  const margen = (x, y) => [[W * x, H * y], [W * (1 - x), H * y], [W * (1 - x), H * (1 - y)], [W * x, H * (1 - y)]];
  if (!mayor || mayor.length < total * 0.08 || mayor.length > total * 0.97) return margen(0.08, 0.06);
  let tl, tr, br, bl;
  let [mtl, mtr, mbr, mbl] = [Infinity, -Infinity, -Infinity, Infinity];
  for (const p of mayor) {
    const x = p % w, y = (p / w) | 0;
    if (x + y < mtl) { mtl = x + y; tl = [x, y]; }
    if (x - y > mtr) { mtr = x - y; tr = [x, y]; }
    if (x + y > mbr) { mbr = x + y; br = [x, y]; }
    if (x - y < mbl) { mbl = x - y; bl = [x, y]; }
  }
  return [tl, tr, br, bl].map(([x, y]) => [(x + 0.5) / k, (y + 0.5) / k]);
}

/** Homografía que lleva los puntos `de` a los puntos `a` (4 parejas). */
function homografia(de, a) {
  const A = [], b = [];
  for (let i = 0; i < 4; i++) {
    const [x, y] = de[i], [u, v] = a[i];
    A.push([x, y, 1, 0, 0, 0, -u * x, -u * y]); b.push(u);
    A.push([0, 0, 0, x, y, 1, -v * x, -v * y]); b.push(v);
  }
  // Gauss con pivote
  for (let c = 0; c < 8; c++) {
    let p = c;
    for (let f = c + 1; f < 8; f++) if (Math.abs(A[f][c]) > Math.abs(A[p][c])) p = f;
    [A[c], A[p]] = [A[p], A[c]]; [b[c], b[p]] = [b[p], b[c]];
    for (let f = c + 1; f < 8; f++) {
      const m = A[f][c] / A[c][c];
      for (let k = c; k < 8; k++) A[f][k] -= m * A[c][k];
      b[f] -= m * b[c];
    }
  }
  const x = new Array(8);
  for (let f = 7; f >= 0; f--) {
    let s = b[f];
    for (let k = f + 1; k < 8; k++) s -= A[f][k] * x[k];
    x[f] = s / A[f][f];
  }
  return [...x, 1];
}

/** Endereza el papel de las cuatro esquinas a un rectángulo y lo devuelve en JPEG. */
export async function enderezar(origen, esquinas) {
  const d = (p, q) => Math.hypot(p[0] - q[0], p[1] - q[1]);
  const [tl, tr, br, bl] = esquinas;
  let ancho = Math.max(d(tl, tr), d(bl, br));
  let alto = Math.max(d(tl, bl), d(tr, br));
  const k = Math.min(1, 2200 / Math.max(ancho, alto));
  ancho = Math.max(16, Math.round(ancho * k));
  alto = Math.max(16, Math.round(alto * k));
  const H = homografia([[0, 0], [ancho, 0], [ancho, alto], [0, alto]], esquinas);
  const W0 = origen.width, H0 = origen.height;
  const src = origen.getContext("2d", { willReadFrequently: true }).getImageData(0, 0, W0, H0).data;
  const salida = document.createElement("canvas");
  salida.width = ancho;
  salida.height = alto;
  const ctx = salida.getContext("2d");
  const img = ctx.createImageData(ancho, alto);
  const o = img.data;
  for (let y = 0; y < alto; y++) {
    for (let x = 0; x < ancho; x++) {
      const z = H[6] * x + H[7] * y + 1;
      const sx = (H[0] * x + H[1] * y + H[2]) / z;
      const sy = (H[3] * x + H[4] * y + H[5]) / z;
      const x0 = Math.floor(sx), y0 = Math.floor(sy);
      const i = (y * ancho + x) * 4;
      if (x0 < 0 || y0 < 0 || x0 >= W0 - 1 || y0 >= H0 - 1) { o[i] = o[i + 1] = o[i + 2] = 255; o[i + 3] = 255; continue; }
      const fx = sx - x0, fy = sy - y0;
      const j = (y0 * W0 + x0) * 4;
      for (let c = 0; c < 3; c++) {
        const a = src[j + c] * (1 - fx) + src[j + 4 + c] * fx;
        const b = src[j + W0 * 4 + c] * (1 - fx) + src[j + W0 * 4 + 4 + c] * fx;
        o[i + c] = a * (1 - fy) + b * fy;
      }
      o[i + 3] = 255;
    }
  }
  ctx.putImageData(img, 0, 0);
  return new Promise((ok) => salida.toBlob(ok, "image/jpeg", 0.9));
}
