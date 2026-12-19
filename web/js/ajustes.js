// Ajustes: datos fiscales, cómo facturas, la cuenta, VeriFactu y tus datos.
import { $, CATEGORIAS, api, aviso, campo, confirmar, errorEnFormulario, fechaCorta, h, icono, limpiarFormulario, ocupado } from "./util.js";
import * as estado from "./estado.js";

const COLORES = [["#1d6f6a", "Verde tinta"], ["#2f4f8f", "Azul"], ["#7a3b69", "Ciruela"], ["#9a5b1e", "Tierra"], ["#2b2b2b", "Negro"], ["#4d7c3a", "Oliva"]];

function formulario(campos, alGuardar, textoBoton = "Guardar") {
  const caja = h("p.aviso-form", { role: "alert", hidden: true });
  const boton = h("button.boton.boton-principal", { type: "submit" }, textoBoton);
  const form = h("form.bloque", { novalidate: true }, ...campos, caja, h("div", null, boton));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    limpiarFormulario(form);
    ocupado(boton, async () => {
      try { await alGuardar(Object.fromEntries(new FormData(form)), form); } catch (err) { errorEnFormulario(form, err); }
    });
  });
  return form;
}
const entrada = (nombre, valor, extra = {}) => h("input.entrada", { name: nombre, value: valor ?? "", ...extra });

export async function vistaAjustes() {
  const p = estado.usuario.perfil;
  const [vf, correo, { proveedores }] = await Promise.all([api("GET", "/api/verifactu"), api("GET", "/api/correo"), api("GET", "/api/proveedores")]);

  const fiscal = formulario([
    h("h2", null, "Tus datos fiscales"),
    h("p.sub", null, "Salen en cada factura que emitas. Para facturar hacen falta el nombre, el NIF y la dirección."),
    campo("Nombre fiscal", entrada("nombre", p.nombre, { autocomplete: "name", maxlength: 120 }), "Tu nombre y apellidos o el de tu empresa."),
    h("div.rejilla-2", null, campo("NIF / CIF", entrada("nif", p.nif, { class: "entrada mono", maxlength: 20, autocomplete: "off" })),
      campo("Teléfono", entrada("telefono", p.telefono, { type: "tel", autocomplete: "tel", maxlength: 30 }))),
    campo("Dirección", entrada("direccion", p.direccion, { autocomplete: "street-address", maxlength: 160 })),
    h("div.rejilla-3", null, campo("Ciudad", entrada("ciudad", p.ciudad, { autocomplete: "address-level2" })),
      campo("Código postal", entrada("cp", p.cp, { autocomplete: "postal-code", inputmode: "numeric", maxlength: 10 })),
      campo("Provincia", entrada("provincia", p.provincia, { autocomplete: "address-level1" }))),
    h("div.rejilla-2", null, campo("Correo en las facturas", entrada("correo", p.correo, { type: "email", autocomplete: "email" })),
      campo("IBAN para cobrar", entrada("iban", p.iban, { class: "entrada mono", autocomplete: "off", spellcheck: false }), "Sale en las facturas que se pagan por transferencia.")),
  ], async (datos) => {
    const r = await api("PUT", "/api/perfil", datos);
    estado.ponerPerfil(r.perfil, r.completo);
    aviso(r.completo.ok ? "Datos fiscales guardados. Ya puedes emitir facturas." : "Guardado. Aún falta: " + r.completo.faltan.join(", ") + ".");
  });
  fiscal.id = "datos";

  const colores = h("div.colores", { role: "radiogroup", "aria-label": "Color de tus facturas" },
    COLORES.map(([c, n]) => h("label", { title: n }, h("input", { type: "radio", name: "color", value: c, checked: (p.color || COLORES[0][0]) === c, "aria-label": n }), h("span", { style: { "--c": c } }))));
  const preferencias = formulario([
    h("h2", null, "Cómo facturas"),
    h("p.sub", null, "Lo que se pone solo en cada factura nueva. Siempre lo puedes cambiar en cada una."),
    h("div.rejilla-2", null,
      campo("IVA habitual", h("select.entrada", { name: "iva" }, ["21", "10", "4", "0"].map((v) => h("option", { value: v, selected: String(p.iva) === v }, `${v} %`)))),
      campo("Retención de IRPF", h("select.entrada", { name: "irpf" }, [["0", "Sin retención"], ["7", "7 % (primeros años)"], ["15", "15 %"], ["19", "19 %"]].map(([v, t]) => h("option", { value: v, selected: String(Number(p.irpf)) === v }, t))))),
    h("div.rejilla-2", null,
      campo("Serie", entrada("serie", p.serie, { class: "entrada mono", maxlength: 6, placeholder: "Sin serie", autocomplete: "off" }), "Delante del número: A → A2026-0001."),
      campo("Días para pagar", entrada("vence_dias", p.vence_dias ?? 30, { type: "number", min: 0, max: 365, inputmode: "numeric" }))),
    campo("Forma de pago", entrada("forma_pago", p.forma_pago, { maxlength: 120 })),
    campo("Pie de las facturas", h("textarea.entrada", { name: "pie", maxlength: 400, rows: 2 }, p.pie || ""), "Por ejemplo, el registro mercantil o una nota de protección de datos."),
    h("div.campo", null, h("span.campo-etq", null, "Color de tus facturas"), colores),
  ], async (datos) => {
    const r = await api("PUT", "/api/perfil", datos);
    estado.ponerPerfil(r.perfil, r.completo);
    aviso("Preferencias guardadas.");
  });
  preferencias.id = "facturacion";

  // — correo de salida —
  const seguridad = h("select.entrada", { name: "seguridad" }, h("option", { value: "starttls" }, "STARTTLS (puerto 587)"), h("option", { value: "ssl" }, "SSL (puerto 465)"));
  seguridad.value = correo.seguridad;
  const puerto = entrada("puerto", correo.puerto, { type: "number", inputmode: "numeric", min: 25, max: 2525 });
  seguridad.addEventListener("change", () => { puerto.value = seguridad.value === "ssl" ? 465 : 587; });
  const estadoCorreo = h("p.cadena", null);
  const probar = h("button.boton.boton-suave", { type: "button", hidden: !correo.configurado, onclick: () => ocupado(probar, async () => {
    try { const r = await api("POST", "/api/correo/probar", {}); aviso(`Correo de prueba enviado a ${r.para}. Mira tu bandeja de entrada.`); }
    catch (err) { aviso(err.message, { tipo: "error" }); }
  }) }, "Enviarme una prueba");
  const quitar = h("button.boton.boton-fantasma", { type: "button", hidden: !correo.configurado, onclick: async () => {
    if (!await confirmar({ titulo: "¿Desconectar tu correo?", texto: "Se borran el servidor y la contraseña. Podrás seguir enviando con tu programa de correo.", boton: "Desconectar" })) return;
    pintarCorreo(await api("PUT", "/api/correo", { borrar: true }));
    envio.reset();
    aviso("Correo desconectado.");
  } }, "Desconectar");
  const pintarCorreo = (c) => {
    estadoCorreo.replaceChildren(icono(c.configurado ? "correo" : "aviso"),
      h("span", null, c.configurado ? `Conectado: tus facturas salen desde ${c.remitente}.` : "Sin conectar: al enviar una factura se abre tu programa de correo."));
    probar.hidden = quitar.hidden = !c.configurado;
  };
  pintarCorreo(correo);
  const envio = formulario([
    h("h2", null, "Correo para enviar facturas"),
    h("p.sub", null, "Las facturas y presupuestos salen desde tu propia dirección, y las respuestas te llegan a ti. La contraseña se guarda cifrada y no se vuelve a enseñar."),
    estadoCorreo,
    h("div.rejilla-2", null, campo("Servidor de salida (SMTP)", entrada("host", correo.host, { placeholder: "smtp.gmail.com", autocomplete: "off", spellcheck: false })),
      campo("Seguridad", seguridad)),
    h("div.rejilla-2", null, campo("Usuario", entrada("usuario", correo.usuario, { autocomplete: "off", placeholder: "tu@correo.es" })),
      campo("Contraseña", entrada("contrasena", "", { type: "password", autocomplete: "new-password", placeholder: correo.tiene_contrasena ? "Guardada · escribe otra para cambiarla" : "" }),
        "En Gmail y Outlook, una contraseña de aplicación, no la de siempre.")),
    h("div.rejilla-2", null, campo("Remitente", entrada("remitente", correo.remitente, { type: "email", placeholder: "Si lo dejas vacío, el usuario" })),
      campo("Puerto", puerto)),
    h("div", { style: { display: "flex", gap: "8px", "flex-wrap": "wrap" } }, probar, quitar),
  ], async (datos, form) => {
    const r = await api("PUT", "/api/correo", datos);
    form.elements.contrasena.value = "";
    form.elements.contrasena.placeholder = r.tiene_contrasena ? "Guardada · escribe otra para cambiarla" : "";
    pintarCorreo(r);
    aviso("Correo guardado. Envíate una prueba para ver que funciona.");
  }, "Guardar el correo");
  envio.id = "correo";

  // — proveedores que recuerdo —
  const listaProv = h("div.proveedores");
  const pintarProveedores = () => {
    if (!proveedores.length) {
      listaProv.replaceChildren(h("p", { style: { "font-size": "var(--t-s)", color: "var(--tinta-3)" } }, "Aún ninguno. Cuando confirmes un gasto con NIF, guardaré cómo se llama el proveedor, su categoría y qué parte es deducible."));
      return;
    }
    listaProv.replaceChildren(...proveedores.map((p) => h("div.proveedor", null,
      h("span.quien", null, h("b", null, p.nombre), h("small.mono", null, p.nif)),
      h("span", null, CATEGORIAS[p.categoria] || "Otros gastos", h("small", null, `${p.deducible} % deducible · ${p.veces === 1 ? "1 gasto" : `${p.veces} gastos`} · ${fechaCorta(p.usado_en.slice(0, 10))}`)),
      h("button.boton.boton-fantasma.boton-peq", { type: "button", "aria-label": `Olvidar ${p.nombre}`, onclick: async (e) => {
        await ocupado(e.currentTarget, async () => {
          await api("DELETE", `/api/proveedores/${p.id}`);
          proveedores.splice(proveedores.indexOf(p), 1);
          aviso(`He olvidado ${p.nombre}. La próxima vez lo leerá la IA desde cero.`);
          pintarProveedores();
        });
      } }, "Olvidar"))));
  };
  pintarProveedores();
  const memoria = h("section.bloque#proveedores", null, h("h2", null, "Proveedores que recuerdo"),
    h("p.sub", null, "Con un proveedor conocido, el tique se lee al momento, sin esperar a la IA, y sale con su nombre bien escrito. Se guardan cifrados."),
    listaProv);

  const cuenta = formulario([
    h("h2", null, "Tu cuenta"),
    campo("Tu nombre", entrada("nombre", estado.usuario.nombre, { autocomplete: "name", maxlength: 80 })),
    h("div.rejilla-2", null, campo("Contraseña actual", entrada("actual", "", { type: "password", autocomplete: "current-password" }), "Solo para cambiar la contraseña."),
      campo("Contraseña nueva", entrada("nueva", "", { type: "password", autocomplete: "new-password", minlength: 8 }))),
  ], async (datos, form) => {
    const envio = { nombre: datos.nombre };
    if (datos.nueva) Object.assign(envio, { actual: datos.actual, nueva: datos.nueva });
    await api("PUT", "/api/yo", envio);
    estado.usuario.nombre = datos.nombre;
    form.elements.actual.value = "";
    form.elements.nueva.value = "";
    aviso(datos.nueva ? "Contraseña cambiada. Las demás sesiones se han cerrado." : "Guardado.");
  });
  cuenta.id = "cuenta";

  const rescate = formulario([
    h("h2", null, "Clave de recuperación"),
    h("p.sub", null, "Tus datos van cifrados con tu contraseña. Si la olvidas, solo se abren con la clave de recuperación. Si la has perdido, crea otra: la anterior deja de valer."),
    campo("Contraseña actual", entrada("actual", "", { type: "password", autocomplete: "current-password" })),
  ], async (datos, form) => {
    const r = await api("PUT", "/api/yo", { rescate_nueva: true, actual: datos.actual });
    form.elements.actual.value = "";
    mostrarRescate(r.rescate);
  }, "Crear una clave nueva");

  const cadena = h("section.bloque#verifactu", null, h("h2", null, "VeriFactu"),
    h("p.cadena" + (vf.rota ? ".rota" : ""), null, icono(vf.rota ? "aviso" : "cadena"),
      h("span", null, vf.registros.length === 0 ? "Aún no hay registros: se crea uno al emitir cada factura."
        : vf.rota ? `La cadena se rompe en el registro ${vf.rota.posicion + 1} (${vf.rota.numero}): ${vf.rota.motivo}.`
          : `${vf.registros.length} ${vf.registros.length === 1 ? "registro" : "registros"} encadenados y sin cambios desde que se emitieron.`)),
    h("p", { style: { "font-size": "var(--t-xs)", color: "var(--tinta-3)" } }, "Cada factura emitida guarda una huella SHA-256 que incluye la de la anterior. ", vf.leyenda, "."));

  const datos = h("section.bloque#mis-datos", null, h("h2", null, "Tus datos"),
    h("p", { style: { "font-size": "var(--t-s)", color: "var(--tinta-2)" } }, "Descarga todo lo que hay en tu cuenta o llévate el libro de facturas y gastos del año para tu gestoría."),
    h("div", { style: { display: "flex", gap: "8px", "flex-wrap": "wrap" } },
      h("a.boton.boton-suave", { href: "/api/exportar", download: "" }, icono("descargar"), "Todos mis datos (JSON)"),
      h("a.boton.boton-suave", { href: `/api/libro.xlsx?anio=${new Date().getFullYear()}`, download: "" }, icono("libro"), `Libro de ${new Date().getFullYear()} (Excel)`)),
    h("details.desplegable", { style: { "margin-top": "8px" } }, h("summary", null, "Borrar la cuenta"),
      h("div", null, h("p", { style: { "font-size": "var(--t-s)", color: "var(--tinta-2)" } }, "Se borra todo: facturas, gastos, documentos y clientes. Descarga antes tus datos: las facturas emitidas hay que conservarlas cuatro años."),
        h("button.boton.boton-peligro", { type: "button", style: { "justify-self": "start" }, onclick: borrarCuenta }, "Borrar mi cuenta"))));

  const indice = h("nav.ajustes-indice", { "aria-label": "Apartados" },
    [["#datos", "Datos fiscales"], ["#facturacion", "Cómo facturas"], ["#correo", "Correo"], ["#proveedores", "Proveedores"], ["#cuenta", "Cuenta"], ["#verifactu", "VeriFactu"], ["#mis-datos", "Tus datos"]]
      .map(([id, t]) => h("a", { href: id, onclick: (e) => { e.preventDefault(); document.querySelector(id).scrollIntoView({ behavior: "smooth" }); } }, t)));
  const nodo = h("div", null, h("div.vista-cabeza", null, h("div", null, h("h1", null, "Ajustes"))),
    h("div.ajustes", null, indice, h("div", null, ...[fiscal, preferencias, envio, memoria, cuenta, rescate, cadena, datos].map((x) => h("section", { id: x.id ? `s-${x.id}` : undefined }, x)))));
  if (!estado.completo.ok) setTimeout(() => fiscal.querySelector("input")?.focus(), 50);
  return { nodo, titulo: "Ajustes" };
}

async function borrarCuenta() {
  const d = $("#modal");
  const pass = h("input.entrada", { type: "password", name: "contrasena", autocomplete: "current-password", required: true });
  const error = h("p.aviso-form", { role: "alert", hidden: true });
  const form = h("form", { method: "dialog", novalidate: true },
    h("h2#modal-titulo", null, "¿Borrar tu cuenta?"),
    h("p", null, "Se borra todo y no se puede recuperar. Escribe tu contraseña para confirmarlo."),
    campo("Contraseña", pass), error,
    h("div.modal-botones", null, h("button.boton.boton-suave", { value: "no", formnovalidate: true }, "Cancelar"),
      h("button.boton.boton-peligro", { value: "si" }, "Borrar todo")));
  form.addEventListener("submit", async (e) => {
    if (e.submitter?.value !== "si") return;
    e.preventDefault();
    try {
      await api("DELETE", "/api/yo", { contrasena: pass.value });
      location.hash = "";
      location.reload();
    } catch (err) { error.textContent = err.message; error.hidden = false; }
  });
  d.replaceChildren(form);
  d.showModal();
  pass.focus();
}

export function mostrarRescate(clave, alta = false) {
  const d = $("#modal");
  const copiar = h("button.boton.boton-suave", { type: "button", onclick: async () => {
    try { await navigator.clipboard.writeText(clave); aviso("Clave copiada."); } catch { aviso("Selecciónala y cópiala a mano."); }
  } }, icono("copiar"), "Copiar");
  const ok = h("input", { type: "checkbox" });
  const seguir = h("button.boton.boton-principal", { value: "si", disabled: true }, alta ? "Seguir: mis datos fiscales" : "Hecho");
  ok.addEventListener("change", () => { seguir.disabled = !ok.checked; });
  d.replaceChildren(h("form", { method: "dialog" },
    h("h2#modal-titulo", null, alta ? "Guarda tu clave de recuperación" : "Tu clave de recuperación nueva"),
    h("p", null, "Tus facturas van cifradas con tu contraseña. Si la olvidas, esta clave es la única forma de entrar. No te la volveremos a enseñar."),
    h("p.clave-rescate", null, clave),
    h("label.casilla", null, ok, h("span", null, "La he guardado en un sitio seguro")),
    h("div.modal-botones", null, copiar, seguir)));
  // esta no se cierra con Escape; al cerrarla, las demás ventanas vuelven a cerrarse con Escape
  const bloquear = (e) => e.preventDefault();
  d.addEventListener("cancel", bloquear);
  d.addEventListener("close", () => d.removeEventListener("cancel", bloquear), { once: true });
  d.showModal();
}
