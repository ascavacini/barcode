import json

# ============================================================
#  n8n: Emissão de boleto Itaú -> CNAB 400 (remessa) + PDF
#  Algoritmo de nosso número/DV/código de barras portado do
#  NetSuite (brl_pl_bnkslp_itau.js + cnabUtilsLib.js).
#  Layout CNAB 400 conferido contra
#  glauberportella/cnab-layouts (config/itau/cnab400/cobranca.yml).
# ============================================================

CONFIG_JS = r"""// ===== CONFIG: dados do cedente =====
// Valores extraídos do arquivo de remessa real gerado pelo NetSuite (R314055.txt).
// Só falta preencher html2pdfBaseUrl / apiToken (seu serviço html2pdf no Render).
const cfg = {
  agencia: "9323",
  conta: "13967",
  dac: "6",
  numeroCarteira: "109",
  codigoCarteira: "I",
  beneficiarioTipoInscricao: "02",  // 02 = CNPJ
  beneficiarioCnpjCpf: "26356125000142",
  nomeEmpresa: "Zig Tecnologia SA  Matriz  SP",

  html2pdfBaseUrl: "https://SEU-APP.onrender.com", // TODO: preencher com a URL do seu app no Render
  apiToken: "",                 // preencher se API_TOKEN estiver configurado no Render
};

cfg.dataGeracao = $now.toFormat('dd/LL/yyyy');

return [{ json: cfg }];
"""

# --- Formulário público: quem vai receber o boleto preenche os próprios dados ---
FORM_TRIGGER_PARAMS = {
    "formTitle": "Solicitação de emissão de boleto",
    "formDescription": "Preencha os dados de quem vai receber o boleto (pagador).",
    "formFields": {
        "values": [
            {"fieldLabel": "Nome do pagador (razão social ou nome completo)", "requiredField": True},
            {"fieldLabel": "CPF ou CNPJ do pagador", "requiredField": True},
            {"fieldLabel": "E-mail do pagador", "fieldType": "email", "requiredField": False},
            {"fieldLabel": "Logradouro (rua e número)", "requiredField": True},
            {"fieldLabel": "Bairro", "requiredField": True},
            {"fieldLabel": "CEP", "requiredField": True},
            {"fieldLabel": "Cidade", "requiredField": True},
            {"fieldLabel": "UF", "requiredField": True},
            {"fieldLabel": "Valor do boleto (R$)", "fieldType": "number", "requiredField": True},
            {"fieldLabel": "Data de vencimento", "fieldType": "date", "requiredField": True},
            {"fieldLabel": "Número do documento / referência", "requiredField": False},
        ]
    },
}

# --- Mapeia a resposta do formulário para o formato usado pelo resto do workflow ---
# Usa $('Formulario solicitacao boleto').first().json em vez de $json: o node
# Config (que fica entre o trigger e este node) retorna um item novo só com os
# dados do cedente, descartando o que veio do formulário — então $json aqui
# seria o Config, não o formulário. Buscar pelo nome do node evita esse problema
# independente de onde este Code node fique na cadeia.
MAPEIA_FORMULARIO_JS = r"""const form = $('Formulario solicitacao boleto').first().json;

// Busca um campo pelo rótulo configurado no Form Trigger. Se a chave exata não
// existir (ex: o n8n normalizou espaços/maiúsculas), tenta um match tolerante
// antes de desistir. Se não achar de jeito nenhum, o erro lista as chaves reais
// que chegaram — assim dá pra corrigir o rótulo certo sem ficar adivinhando.
function getField(label, required = true) {
  if (form[label] !== undefined && form[label] !== "") return form[label];
  const normalize = (s) => String(s).toLowerCase().trim().replace(/\s+/g, " ");
  const target = normalize(label);
  const foundKey = Object.keys(form).find((k) => normalize(k) === target);
  if (foundKey !== undefined && form[foundKey] !== undefined && form[foundKey] !== "") return form[foundKey];
  if (!required) return "";
  throw new Error(
    `Campo do formulário não encontrado: "${label}". Chaves recebidas: ${JSON.stringify(Object.keys(form))}`
  );
}

function onlyDigits(v) { return String(v || "").replace(/\D/g, ""); }
function isoToBr(iso) {
  // O campo de data do Form Trigger pode vir como "2026-08-15" ou como um
  // datetime completo "2026-08-15T00:00:00.000Z" — pega só os 10 primeiros
  // caracteres (YYYY-MM-DD) e ignora hora/timezone se vierem junto.
  const datePart = String(iso).slice(0, 10);
  const match = datePart.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!match) throw new Error(`Data de vencimento em formato inesperado: "${iso}"`);
  const [, y, m, d] = match;
  return `${d}/${m}/${y}`;
}

const cpfCnpj = onlyDigits(getField("CPF ou CNPJ do pagador"));

return [{
  json: {
    pagadorNome: getField("Nome do pagador (razão social ou nome completo)"),
    pagadorEmail: getField("E-mail do pagador", false),
    pagadorCnpjCpf: cpfCnpj,
    pagadorTipoInscricao: cpfCnpj.length === 11 ? "01" : "02", // 01=CPF (11 díg.), 02=CNPJ (14 díg.)
    pagadorLogradouro: getField("Logradouro (rua e número)"),
    pagadorBairro: getField("Bairro"),
    pagadorCep: onlyDigits(getField("CEP")),
    pagadorCidade: getField("Cidade"),
    pagadorUf: String(getField("UF") || "").toUpperCase().slice(0, 2),
    valor: Number(getField("Valor do boleto (R$)")),
    vencimento: isoToBr(getField("Data de vencimento")),
    numeroDocumento: getField("Número do documento / referência", false),
    usoEmpresa: "",
  },
}];
"""

# --- Gera o nosso número sequencial (contador simples via static data do n8n) ---
# ATENÇÃO: isso é um contador PRÓPRIO deste workflow, independente do NetSuite.
# Como a mesma agência/conta/carteira (9323/13967/109) já é usada pelo NetSuite,
# existe risco de colisão de nosso número entre os dois sistemas. Antes de usar em
# volume real, definam uma faixa reservada ou uma carteira separada para o n8n.
GERA_NOSSO_NUMERO_JS = r"""const staticData = $getWorkflowStaticData('global');
staticData.ultimoNossoNumero = Number(staticData.ultimoNossoNumero || 0) + 1;

return [{
  json: {
    ...$json,
    nossoNumeroSequencial: String(staticData.ultimoNossoNumero),
  },
}];
"""

# --- Calcula nosso número / DAC / código de barras / linha digitável (porte NetSuite) ---
CALC_CNAB_JS = r"""// Porte fiel de brl_pl_bnkslp_itau.js + cnabUtilsLib.js (NetSuite Brazil Localization)
function padStart(value, char, length) { return String(value).padStart(length, char); }

function module10(value) {
  var mult = 2, resultString = "";
  for (var i = value.length - 1; i >= 0; i--) {
    resultString = mult * parseInt(value.charAt(i), 10) + resultString;
    if (--mult < 1) mult = 2;
  }
  var sum = 0;
  for (var j = 0; j < resultString.length; j++) sum += parseInt(resultString.charAt(j), 10);
  sum = sum % 10;
  if (sum != 0) sum = 10 - sum;
  return sum.toString();
}

function module11(value, digitQty, base) {
  var dig;
  for (var n = 1; n <= digitQty; n++) {
    var sum = 0, mult = 2;
    for (var i = value.length - 1; i >= 0; i--) {
      sum += mult * parseInt(value.charAt(i), 10);
      if (++mult > base) mult = 2;
    }
    dig = sum % 11;
    dig = 11 - dig;
    if (dig == 0 || dig == 1 || dig > 9) return 1;
  }
  return dig;
}

function getExpirationFactor(date) {
  var match = String(date).match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
  if (!match) throw new Error('Data de vencimento em formato inválido (esperado DD/MM/YYYY): "' + date + '"');
  var DAY_MS = 1000 * 3600 * 24;
  var startDate = Date.UTC(1997, 9, 7);
  var newStartDate = Date.UTC(2025, 1, 22);
  var dueDate = Date.UTC(Number(match[3]), Number(match[2]) - 1, Number(match[1]));
  if (dueDate >= newStartDate) {
    return Math.floor(1000 + Math.abs(dueDate - newStartDate) / DAY_MS);
  }
  return Math.floor(Math.abs(dueDate - startDate) / DAY_MS);
}

function dacNossoNumeroItau(context) {
  var portfolioExceptions = ["126", "131", "146", "150", "158"];
  var portfolioCode = context.bankingInformation.billingPortfolioCode;
  var base;
  if (portfolioExceptions.indexOf(portfolioCode) === -1) {
    base = padStart(context.bankingInformation.branchNumber, "0", 4) +
      padStart(context.bankingInformation.accountNumber, "0", 5) +
      portfolioCode +
      padStart(context.bankingInformation.currentNossoNumero, "0", 8);
  } else {
    base = portfolioCode + padStart(context.bankingInformation.currentNossoNumero.toString(), "0", 8);
  }
  return module10(base.replace(".", ""));
}

var CURRENCY = "9";

function generateBarcode(context) {
  var barCode = "";
  barCode += padStart(context.bankCode, "0", 3);
  barCode += CURRENCY;
  barCode += "#";
  barCode += padStart(context.expirationFactor, "0", 4);
  barCode += padStart(Number(context.total).toFixed(2).replace(",", "").replace(".", ""), "0", 10);
  barCode += padStart(context.bankingInformation.billingPortfolioCode, "0", 3);
  barCode += padStart(context.bankingInformation.currentNossoNumero, "0", 8);
  barCode += dacNossoNumeroItau(context);
  barCode += padStart(context.bankingInformation.branchNumber, "0", 4);
  barCode += padStart(context.bankingInformation.accountNumber, "0", 5);
  var m10 = padStart(context.bankingInformation.branchNumber, "0", 4) + padStart(context.bankingInformation.accountNumber, "0", 5);
  barCode += module10(m10);
  barCode += "000";
  var dv = module11(barCode.replace("#", ""), 1, 9).toString();
  return barCode.replace("#", dv);
}

function generateNumericIdentification(context) {
  var amount = context.total.replace(/\D/g, "");
  var barcode = generateBarcode(context);
  var nossoNumero = padStart(context.bankingInformation.currentNossoNumero, "0", 8);
  var dacNossoNumero = dacNossoNumeroItau(context);
  var contaDv = padStart(context.bankingInformation.accountNumber, "0", 5) + padStart(context.bankingInformation.accountCheckDigit.toString(), "0", 1);

  var g1 = padStart(context.bankCode, "0", 3) + CURRENCY +
    padStart(context.bankingInformation.billingPortfolioCode.substring(0, 1), "0", 1) + "." +
    padStart(context.bankingInformation.billingPortfolioCode.substring(1, 3), "0", 2) +
    nossoNumero.substring(0, 2);
  g1 += module10(g1.replace(".", ""));

  var g2 = nossoNumero.substring(2, nossoNumero.length - 1) + "." +
    nossoNumero.substring(nossoNumero.length - 1) + dacNossoNumero +
    padStart(context.bankingInformation.branchNumber.substring(0, 3), "0", 3);
  g2 += module10(g2.replace(".", ""));

  var g3 = padStart(context.bankingInformation.branchNumber.substring(3, 4), "0", 1) +
    contaDv.substring(0, 4) + "." + contaDv.substring(4, 6) + "000";
  g3 += module10(g3.replace(".", ""));

  var g4 = barcode.substring(4, 5);
  var g5 = padStart(context.expirationFactor, "0", 4) + padStart(Number(amount).toString(), "0", 10);

  return [g1, g2, g3, g4, g5].join(" ");
}

function generateNossoNumero(context) {
  var dv = dacNossoNumeroItau(context);
  var carteira = padStart(context.bankingInformation.billingPortfolioCode, "0", 3);
  return { nossoNumero: carteira + "/" + padStart(context.bankingInformation.currentNossoNumero, "0", 8) + "-" + dv, nossoNumeroDV: dv };
}

const cfg = $('Config').first().json;

const bankingInformation = {
  branchNumber: String(cfg.agencia),
  accountNumber: String(cfg.conta),
  accountCheckDigit: cfg.dac,
  billingPortfolioCode: String(cfg.numeroCarteira),
  currentNossoNumero: String($json.nossoNumeroSequencial),
};

const context = {
  bankCode: "341",
  bankingInformation,
  expirationFactor: getExpirationFactor($json.vencimento).toString(),
  total: Number($json.valor).toString(),
};

const nn = generateNossoNumero(context);

return [{
  json: {
    ...$json,
    nossoNumero: nn.nossoNumero,
    nossoNumeroDV: nn.nossoNumeroDV,
    barCode: generateBarcode(context),
    linhaDigitavel: generateNumericIdentification(context),
    expirationFactor: context.expirationFactor,
  },
}];
"""

# --- Monta o arquivo de remessa CNAB 400 (header + detalhe+multa por boleto + trailer) ---
# Layout conferido em duas fontes: config/itau/cnab400/cobranca.yml (glauberportella/cnab-layouts)
# e um arquivo de remessa REAL gerado pelo NetSuite (R314055.txt) comparado campo a campo.
# Achados na comparação com o arquivo real:
#  - toda linha de detalhe (segmento 1) é seguida por um segmento 2 (multa), mesmo com multa=0
#  - campos alfanuméricos NÃO são forçados para maiúsculas (mantém o case original)
#  - desconto_ate, quando não há desconto configurado, o NetSuite preenche com a própria data
#    de vencimento (não zera)
#  - data_mora, quando não configurada, o NetSuite preenche com vencimento + 1 dia (não zera)
MONTA_REMESSA_JS = r"""function stripAccents(s) {
  return String(s || "").normalize("NFD").replace(/\p{Diacritic}/gu, "");
}
function num(value, size) {
  const digits = String(value ?? "0").replace(/\D/g, "");
  return digits.padStart(size, "0").slice(-size);
}
function alpha(value, size) {
  return stripAccents(value).slice(0, size).padEnd(size, " ");
}
function dec(value, intDigits, decDigits) {
  const cents = Math.round(Number(value || 0) * Math.pow(10, decDigits));
  return String(cents).padStart(intDigits + decDigits, "0").slice(-(intDigits + decDigits));
}
function parseDateBR(dateStr) {
  const match = String(dateStr).match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
  if (!match) throw new Error(`Data em formato inválido (esperado DD/MM/YYYY): "${dateStr}"`);
  const [, d, m, y] = match;
  const date = new Date(Number(y), Number(m) - 1, Number(d));
  if (isNaN(date.getTime())) throw new Error(`Data inválida: "${dateStr}"`);
  return date;
}
function addDays(dateStr, days) {
  const date = parseDateBR(dateStr);
  date.setDate(date.getDate() + days);
  return date;
}
function dateDDMMAA(dateOrStr) {
  if (!dateOrStr) return "000000";
  const date = dateOrStr instanceof Date ? dateOrStr : parseDateBR(dateOrStr);
  const d = String(date.getDate()).padStart(2, "0");
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const y = String(date.getFullYear()).slice(-2);
  return d + m + y;
}
function dateDDMMAAAA(dateOrStr) {
  if (!dateOrStr) return "00000000";
  const date = dateOrStr instanceof Date ? dateOrStr : parseDateBR(dateOrStr);
  const d = String(date.getDate()).padStart(2, "0");
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const y = String(date.getFullYear());
  return d + m + y;
}

const cfg = $('Config').first().json;

function buildHeader() {
  let l = "";
  l += "0";
  l += "1";
  l += alpha("REMESSA", 7);
  l += "01";
  l += alpha("COBRANCA", 15);
  l += num(cfg.agencia, 4);
  l += "00";
  l += num(cfg.conta, 5);
  l += num(cfg.dac, 1);
  l += " ".repeat(8);
  l += alpha(cfg.nomeEmpresa, 30);
  l += "341";
  l += alpha("BANCO ITAU SA", 15);
  l += dateDDMMAA(cfg.dataGeracao);
  l += " ".repeat(294);
  l += num(1, 6);
  return l;
}

function buildDetail(b, seq) {
  let l = "";
  l += "1";
  l += cfg.beneficiarioTipoInscricao;
  l += num(cfg.beneficiarioCnpjCpf, 14);
  l += num(cfg.agencia, 4);
  l += "00";
  l += num(cfg.conta, 5);
  l += num(cfg.dac, 1);
  l += " ".repeat(4);
  l += "0000";
  l += alpha(b.usoEmpresa || "", 25);
  l += num(b.nossoNumeroSequencial, 8);
  l += num(0, 13); // quantidade_moeda: numérico, zero-padded (não espaços)
  l += num(cfg.numeroCarteira, 3);
  l += " ".repeat(21);
  l += cfg.codigoCarteira;
  l += b.codigoOcorrencia || "01";
  l += alpha(b.numeroDocumento, 10);
  l += dateDDMMAA(b.vencimento);
  l += dec(b.valor, 11, 2);
  l += "341";
  l += "00000";
  l += alpha(b.especie || "01", 2);
  l += b.aceite || "N";
  l += dateDDMMAA(cfg.dataGeracao);
  l += alpha(b.instrucao1 || "", 2);
  l += alpha(b.instrucao2 || "", 2);
  l += dec(b.jurosDia || 0, 11, 2);
  l += dateDDMMAA(b.descontoAte);
  l += dec(b.valorDesconto || 0, 11, 2);
  l += dec(0, 11, 2);
  l += dec(0, 11, 2);
  l += b.pagadorTipoInscricao;
  l += num(b.pagadorCnpjCpf, 14);
  l += alpha(b.pagadorNome, 30);
  l += " ".repeat(10);
  l += alpha(b.pagadorLogradouro, 40);
  l += alpha(b.pagadorBairro, 12);
  l += num(b.pagadorCep, 8);
  l += alpha(b.pagadorCidade, 15);
  l += alpha(b.pagadorUf, 2);
  l += alpha(b.sacadorAvalista || "", 30);
  l += " ".repeat(4);
  // data_mora: se não informada, NetSuite usa vencimento + 1 dia (confirmado no arquivo real)
  l += dateDDMMAA(b.dataMora ? b.dataMora : addDays(b.vencimento, 1));
  l += num(b.diasProtesto || 0, 2);
  l += " ";
  l += num(seq, 6);
  return l;
}

// Segmento 2 (multa) — sempre presente após cada detalhe, mesmo sem multa configurada
function buildSegmento2(b, seq) {
  let l = "";
  l += "2";
  l += b.codigoMulta || "1";
  // data_multa: se não informada, NetSuite usa vencimento + 1 dia (confirmado no arquivo real)
  l += dateDDMMAAAA(b.dataMulta ? b.dataMulta : addDays(b.vencimento, 1));
  l += dec(b.valorMulta || 0, 11, 2);
  l += " ".repeat(371);
  l += num(seq, 6);
  return l;
}

function buildTrailer(seq) {
  let l = "";
  l += "9";
  l += " ".repeat(393);
  l += num(seq, 6);
  return l;
}

// fix no default de desconto_ate feito dentro de buildDetail via este helper
function withDescontoDefault(b) {
  return { ...b, descontoAte: b.descontoAte || b.vencimento };
}

const boletos = items.map((i) => withDescontoDefault(i.json));
const lines = [buildHeader()];
boletos.forEach((b, idx) => {
  const seqDetalhe = idx * 2 + 2;
  lines.push(buildDetail(b, seqDetalhe));
  lines.push(buildSegmento2(b, seqDetalhe + 1));
});
lines.push(buildTrailer(boletos.length * 2 + 2));

// checagem de sanidade: toda linha CNAB400 deve ter exatamente 400 caracteres
lines.forEach((l, idx) => {
  if (l.length !== 400) throw new Error(`Linha ${idx + 1} do CNAB ficou com ${l.length} caracteres (esperado 400)`);
});

const remessaText = lines.join("\r\n") + "\r\n";
const fileName = `CB${cfg.dataGeracao.split("/").reverse().join("").slice(2)}.REM`;

return [{
  json: { fileName, totalBoletos: boletos.length },
  binary: {
    data: {
      data: Buffer.from(remessaText, "latin1").toString("base64"),
      mimeType: "text/plain",
      fileName,
    },
  },
}];
"""

# --- Busca a imagem do código de barras no serviço html2pdf/app.py (endpoint /barcode) ---
def http_barcode_node(name, pos):
    return {
        "parameters": {
            "method": "POST",
            "url": "={{ $('Config').first().json.html2pdfBaseUrl }}/barcode",
            "sendHeaders": True,
            "headerParameters": {"parameters": [
                {"name": "X-API-Token", "value": "={{ $('Config').first().json.apiToken }}"},
                {"name": "Content-Type", "value": "application/json"},
            ]},
            "sendBody": True, "specifyBody": "json",
            "jsonBody": "={{ JSON.stringify({ code: $json.barCode }) }}",
        },
        "id": name.lower().replace(" ", "-"), "name": name,
        "type": "n8n-nodes-base.httpRequest", "typeVersion": 4.2, "position": pos,
    }


GERA_HTML_JS = r"""// Adaptado do Advanced PDF/HTML Template do NetSuite (Itau Bank Slip Template),
// removendo tags específicas do NetSuite (<pdf>, <@filecabinet>, <barcode>) e
// usando a imagem do código de barras vinda do endpoint /barcode.
const b = $json;
const cfg = $('Config').first().json;

const valorFmt = Number(b.valor).toLocaleString('pt-BR', { minimumFractionDigits: 2 });
const hoje = cfg.dataGeracao;

const html = `
<html>
<head>
<style>
  * { font-family: sans-serif; font-size: 8pt; }
  table { border-collapse: collapse; width: 540px; table-layout: fixed; }
  td { border: none; padding: 3px; vertical-align: top; }
  .b { border: 1px solid #000; }
  .lbl { font-weight: bold; }
</style>
</head>
<body>
  <table><tr>
    <td class="b" style="width:320px"><span class="lbl">Nome do Beneficiário</span><br>${cfg.nomeEmpresa}</td>
    <td class="b" style="width:110px"><span class="lbl">Vencimento</span><br>${b.vencimento}</td>
    <td class="b" style="width:110px"><span class="lbl">Valor</span><br>R$ ${valorFmt}</td>
  </tr></table>
  <table><tr>
    <td class="b" colspan="2"><span class="lbl">Agência/Código Beneficiário</span><br>${cfg.agencia}/${cfg.conta}</td>
    <td class="b"><span class="lbl">Nosso Número</span><br>${b.nossoNumero}</td>
  </tr></table>
  <div style="border-top:1px dashed #000; margin:10px 0;"></div>
  <table><tr>
    <td style="width:40px" class="b"><b>341-7</b></td>
    <td style="text-align:right"><b>${b.linhaDigitavel}</b></td>
  </tr></table>
  <table><tr>
    <td class="b" colspan="4">ATÉ O VENCIMENTO, PAGUE EM QUALQUER BANCO OU CORRESPONDENTE NÃO BANCÁRIO. APÓS O VENCIMENTO, ACESSE ITAU.COM.BR/BOLETOS.</td>
  </tr></table>
  <table><tr>
    <td class="b" style="width:90px"><span class="lbl">Data Documento</span><br>${hoje}</td>
    <td class="b" style="width:95px"><span class="lbl">Nº Documento</span><br>${b.numeroDocumento}</td>
    <td class="b" style="width:60px"><span class="lbl">Carteira</span><br>${cfg.numeroCarteira}</td>
    <td class="b"><span class="lbl">(=) Valor Documento</span><br>R$ ${valorFmt}</td>
  </tr></table>
  <table><tr>
    <td class="b"><span class="lbl">Instruções</span><br>Sr. Caixa, não receber após o vencimento.</td>
  </tr></table>
  <table><tr>
    <td class="b" style="height:60px"><span class="lbl">Pagador</span><br>${b.pagadorNome} - ${b.pagadorCnpjCpf}<br>${b.pagadorLogradouro}, ${b.pagadorBairro}, ${b.pagadorCidade}/${b.pagadorUf}</td>
  </tr></table>
  <table><tr>
    <td><img src="data:image/png;base64,${b.png_base64}" style="height:50px" /></td>
    <td style="text-align:right; vertical-align:bottom;">FICHA DE COMPENSAÇÃO</td>
  </tr></table>
</body>
</html>`;

return [{ json: { ...b, html } }];
"""


def http_pdf_node(name, pos):
    return {
        "parameters": {
            "method": "POST",
            "url": "={{ $('Config').first().json.html2pdfBaseUrl }}/html-to-pdf",
            "sendHeaders": True,
            "headerParameters": {"parameters": [
                {"name": "X-API-Token", "value": "={{ $('Config').first().json.apiToken }}"},
                {"name": "Content-Type", "value": "application/json"},
            ]},
            "sendBody": True, "specifyBody": "json",
            "jsonBody": "={{ JSON.stringify({ html: $json.html }) }}",
            "options": {"response": {"response": {"responseFormat": "file"}}},
        },
        "id": name.lower().replace(" ", "-"), "name": name,
        "type": "n8n-nodes-base.httpRequest", "typeVersion": 4.2, "position": pos,
    }


def node(name, ntype, tv, pos, params):
    return {"parameters": params, "id": name.lower().replace(" ", "-").replace("?", ""),
            "name": name, "type": ntype, "typeVersion": tv, "position": pos}


def code_node(name, pos, js):
    return node(name, "n8n-nodes-base.code", 2, pos, {"language": "javaScript", "jsCode": js})


def form_trigger_node(name, pos):
    return node(name, "n8n-nodes-base.formTrigger", 2.2, pos, FORM_TRIGGER_PARAMS)


nodes = [
    form_trigger_node("Formulario solicitacao boleto", [-620, 300]),
    code_node("Config", [-400, 300], CONFIG_JS),
    code_node("Mapeia dados do formulario", [-180, 300], MAPEIA_FORMULARIO_JS),
    code_node("Gera nosso numero", [40, 300], GERA_NOSSO_NUMERO_JS),
    code_node("Calcula CNAB Itau", [260, 300], CALC_CNAB_JS),

    # ramo remessa CNAB400
    code_node("Monta remessa CNAB400", [500, 150], MONTA_REMESSA_JS),

    # ramo PDF
    http_barcode_node("Busca barcode PNG", [500, 450]),
    code_node("Gera HTML boleto", [720, 450], GERA_HTML_JS),
    http_pdf_node("HTML -> PDF", [940, 450]),
]

connections = {
    "Formulario solicitacao boleto": {"main": [[{"node": "Config", "type": "main", "index": 0}]]},
    "Config": {"main": [[{"node": "Mapeia dados do formulario", "type": "main", "index": 0}]]},
    "Mapeia dados do formulario": {"main": [[{"node": "Gera nosso numero", "type": "main", "index": 0}]]},
    "Gera nosso numero": {"main": [[{"node": "Calcula CNAB Itau", "type": "main", "index": 0}]]},
    "Calcula CNAB Itau": {"main": [[
        {"node": "Monta remessa CNAB400", "type": "main", "index": 0},
        {"node": "Busca barcode PNG", "type": "main", "index": 0},
    ]]},
    "Busca barcode PNG": {"main": [[{"node": "Gera HTML boleto", "type": "main", "index": 0}]]},
    "Gera HTML boleto": {"main": [[{"node": "HTML -> PDF", "type": "main", "index": 0}]]},
}

workflow = {
    "name": "Itau - Emissao de Boleto (CNAB 400 + PDF)",
    "nodes": nodes,
    "connections": connections,
    "settings": {"executionOrder": "v1"},
}

with open(r"C:\SaquesTickets\n8n-itau-boleto-cnab.json", "w", encoding="utf-8") as f:
    json.dump(workflow, f, ensure_ascii=False, indent=2)

print("OK - arquivo gerado com", len(nodes), "nos")
