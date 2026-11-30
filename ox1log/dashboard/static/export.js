/* 0x1LOG Markdown event exporter. Shared by Download .md and Copy .md. */
(function (global) {
  "use strict";

  function pad2(n) { return n < 10 ? "0" + n : String(n); }

  function fmtTime(ts) {
    if (ts == null || isNaN(Number(ts))) return "";
    var d = new Date(Number(ts) * 1000);
    return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate()) + " " +
      pad2(d.getHours()) + ":" + pad2(d.getMinutes()) + ":" + pad2(d.getSeconds()) + "." +
      String(d.getMilliseconds()).padStart(3, "0");
  }

  function fmtStamp(ts) {
    if (ts == null || isNaN(Number(ts))) return "";
    var d = new Date(Number(ts) * 1000);
    return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate()) + "_" +
      pad2(d.getHours()) + pad2(d.getMinutes()) + pad2(d.getSeconds());
  }

  function fmtDur(ms) {
    var n = Number(ms);
    if (ms == null || isNaN(n)) return "";
    if (n >= 1000) return (n / 1000).toFixed(n >= 10000 ? 1 : 2) + " s";
    return (n >= 100 ? n.toFixed(0) : n.toFixed(1)) + " ms";
  }

  function fmtNum(n) {
    if (n == null || isNaN(Number(n))) return "";
    return Number(n).toLocaleString("en-US", { maximumFractionDigits: 1 });
  }

  function firstLine(s) {
    if (s == null) return "";
    return String(s).split("\n")[0].trim();
  }

  var STANDARD_KEYS = {
    method: 1, path: 1, query: 1, status: 1, duration_ms: 1, client: 1, user_agent: 1,
    signature: 1, logger: 1, pathname: 1, lineno: 1, func: 1, exc_type: 1, exc_message: 1,
    origin: 1, request_headers: 1, request_body: 1, response_headers: 1, response_body: 1, parent_id: 1,
    name: 1, span_type: 1, span_id: 1, parent_span_id: 1, error: 1, model: 1,
    prompt_tokens: 1, completion_tokens: 1, total_tokens: 1, system_prompt: 1, messages: 1,
    tool_calls: 1, completion: 1, input: 1, output: 1,
  };

  function sanitizeSlug(s, maxLen) {
    var clean = String(s == null ? "" : s)
      .replace(/[^A-Za-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "");
    if (maxLen && clean.length > maxLen) {
      clean = clean.slice(0, maxLen).replace(/-+$/g, "");
    }
    return clean;
  }

  function codeBlock(lang, text) {
    var str = String(text == null ? "" : text);
    var matches = str.match(/`+/g);
    var maxRun = 0;
    if (matches) {
      for (var i = 0; i < matches.length; i++) {
        if (matches[i].length > maxRun) maxRun = matches[i].length;
      }
    }
    var fence = Array(Math.max(3, maxRun + 1) + 1).join("`");
    return fence + (lang || "") + "\n" + str + "\n" + fence;
  }

  function formatBody(val) {
    var truncated = false;
    var lang = "text";
    var content;

    if (typeof val === "object" && val !== null) {
      var clean = val;
      if (!Array.isArray(val) && val._truncated) {
        truncated = true;
        clean = Object.assign({}, val);
        delete clean._truncated;
      }
      lang = "json";
      try { content = JSON.stringify(clean, null, 2); } catch (err) { lang = "text"; content = String(val); }
    } else if (typeof val === "string") {
      var raw = val;
      var suffix = "\n... [truncated]";
      if (raw.length >= suffix.length && raw.slice(-suffix.length) === suffix) {
        truncated = true;
        raw = raw.slice(0, -suffix.length);
      } else if (/^<multipart\/form-data body \(\d+ bytes\+\)>$/.test(raw)) {
        truncated = true;
      }
      content = raw;
      try {
        var parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") {
          if (!Array.isArray(parsed) && parsed._truncated) {
            truncated = true;
            delete parsed._truncated;
          }
          lang = "json";
          content = JSON.stringify(parsed, null, 2);
        }
      } catch (err) { /* keep raw text */ }
    } else {
      content = String(val);
    }

    var block = codeBlock(lang, content);
    return truncated ? "> Note: Body was truncated at capture time.\n\n" + block : block;
  }

  function formatHttpSide(heading, headers, body, emptyNote) {
    var parts = ["## " + heading];
    var hKeys = headers ? Object.keys(headers) : [];
    var hasHeaders = hKeys.length > 0;
    var hasBody = body !== undefined && body !== null;
    if (!hasHeaders && !hasBody) {
      parts.push(emptyNote);
      return parts.join("\n\n");
    }
    if (hasHeaders) {
      var hLines = hKeys.map(function (k) { return k + ": " + headers[k]; }).join("\n");
      parts.push("### Headers\n\n" + codeBlock("http", hLines));
    }
    if (hasBody) {
      parts.push("### Body\n\n" + formatBody(body));
    }
    return parts.join("\n\n");
  }

  function buildSlug(e, d) {
    if (e.type === "request") {
      var method = sanitizeSlug(d.method || "REQ", 10) || "REQ";
      var statusPart = d.status != null ? "_" + sanitizeSlug(d.status, 8) : "";
      var maxPath = Math.max(8, 48 - method.length - 1 - statusPart.length);
      var rawPath = d.path && d.path !== "/" ? d.path : "root";
      var pathSlug = sanitizeSlug(rawPath, maxPath) || "root";
      return method + "-" + pathSlug + statusPart;
    }
    if (e.type === "span") {
      var spanStatus = "_" + (d.status === "error" ? "error" : "ok");
      var maxName = Math.max(8, 48 - 5 - spanStatus.length);
      var nameSlug = sanitizeSlug(d.name || firstLine(e.message) || "event", maxName) || "event";
      return "span-" + nameSlug + spanStatus;
    }
    if (e.type === "error") {
      var errSlug = sanitizeSlug(d.exc_type || firstLine(e.message) || "error", 42) || "error";
      return "error-" + errSlug;
    }
    var logSlug = sanitizeSlug(e.level || "log", 44) || "log";
    return "log-" + logSlug;
  }

  function eventFilename(e) {
    e = e || {};
    var d = e.data || {};
    var parts = [];
    var stamp = fmtStamp(e.ts);
    if (stamp) parts.push(stamp);
    parts.push(buildSlug(e, d) || "event");
    if (e.id != null && e.id !== "") {
      var idPart = String(e.id).replace(/[^A-Za-z0-9_-]+/g, "");
      if (idPart) parts.push(idPart);
    }
    return parts.join("_") + ".md";
  }

  function formatLocation(d) {
    if (!d.pathname) return null;
    return d.pathname + ":" + d.lineno + (d.func ? " in " + d.func : "");
  }

  function eventToMarkdown(e) {
    e = e || {};
    var d = e.data || {};
    var title;
    var meta = [];
    var sections = [];

    function addMeta(k, v) {
      if (v === null || v === undefined || v === "") return;
      meta.push("- **" + k + ":** " + String(v));
    }
    function addSection(heading, body) {
      sections.push("## " + heading + "\n\n" + body);
    }

    addMeta("Type", e.type);
    addMeta("Event ID", e.id);
    addMeta("Time", fmtTime(e.ts));

    if (e.type === "request") {
      title = (d.method || "?") + " " + (d.path || "?") + (d.status != null ? " -> " + d.status : "");
      addMeta("Status", d.status);
      addMeta("Duration", d.duration_ms == null ? null : fmtDur(d.duration_ms));
      addMeta("Query", d.query ? "?" + d.query : null);
      addMeta("Client", d.client);
      addMeta("User agent", d.user_agent);
      addMeta("Span ID", d.span_id);
      addMeta("Upstream parent", d.parent_id);
      sections.push(formatHttpSide("Request", d.request_headers, d.request_body, "_No request headers or body captured._"));
      sections.push(formatHttpSide("Response", d.response_headers, d.response_body, "_No response headers or body captured._"));
    } else if (e.type === "span") {
      title = d.name || firstLine(e.message) || "Span";
      addMeta("Span type", d.span_type);
      addMeta("Status", d.status === "error" ? "Failed" : "OK");
      addMeta("Model", d.model);
      addMeta("Duration", d.duration_ms == null ? null : fmtDur(d.duration_ms));
      addMeta("Span ID", d.span_id);
      addMeta("Parent span", d.parent_span_id);
      if (d.total_tokens != null) {
        addMeta("Tokens", fmtNum(d.total_tokens) + " (prompt " + fmtNum(d.prompt_tokens || 0) + ", completion " + fmtNum(d.completion_tokens || 0) + ")");
      }
      if (d.error) {
        addSection("Error", "- **Exception:** " + (d.error.exc_type || "Span failed") + "\n- **Message:** " + (d.error.exc_message || "The span ended with an error."));
      }
      if (d.system_prompt) addSection("System prompt", codeBlock("text", d.system_prompt));
      if (d.messages !== undefined && d.messages !== null) addSection("Messages", formatBody(d.messages));
      if (d.tool_calls && d.tool_calls.length) addSection("Tool calls", formatBody(d.tool_calls));
      if (d.completion !== undefined && d.completion !== null) addSection("Completion", formatBody(d.completion));
      if (d.input !== undefined && d.input !== null && d.messages === undefined) addSection("Input", formatBody(d.input));
      if (d.output !== undefined && d.output !== null && d.completion === undefined) addSection("Output", formatBody(d.output));
    } else if (e.type === "error") {
      title = d.exc_type || firstLine(e.message) || "Error";
      addMeta("Level", e.level);
      addMeta("Signature", d.signature);
      addMeta("Logger", d.logger);
      addMeta("Location", formatLocation(d));
      if (d.method) addMeta("Request", d.method + " " + (d.path || ""));
      addMeta("Captured by", d.origin);

      var reason = d.exc_message || "";
      if (!reason && e.message) {
        var first = firstLine(e.message);
        if (first.indexOf(":") !== -1) reason = first.slice(first.indexOf(":") + 1).trim();
      }
      var errLines = ["- **Exception:** " + (d.exc_type || "Error")];
      if (reason) errLines.push("- **Message:** " + reason);
      if (d.signature) errLines.push("- **Signature:** " + d.signature);
      addSection("Error", errLines.join("\n"));
    } else {
      title = firstLine(e.message) || "Log";
      addMeta("Level", e.level);
      addMeta("Logger", d.logger);
      addMeta("Location", formatLocation(d));
    }

    var extraObjects = {};
    Object.keys(d).forEach(function (k) {
      if (STANDARD_KEYS[k] || d[k] == null) return;
      if (typeof d[k] === "object") extraObjects[k] = d[k];
      else addMeta(k, String(d[k]));
    });
    addMeta("Trace ID", e.trace_id);

    if (e.message && e.type !== "request" && e.type !== "span") {
      var isTb = String(e.message).indexOf("Traceback") !== -1;
      addSection(isTb ? "Traceback" : "Message", codeBlock("text", e.message));
    }
    if (Object.keys(extraObjects).length) {
      addSection("Attributes", formatBody(extraObjects));
    }

    var blocks = ["# " + title];
    if (meta.length) blocks.push(meta.join("\n"));
    for (var i = 0; i < sections.length; i++) blocks.push(sections[i]);
    return blocks.join("\n\n") + "\n";
  }

  var api = { eventToMarkdown: eventToMarkdown, eventFilename: eventFilename };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else global.Ox1logExport = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
