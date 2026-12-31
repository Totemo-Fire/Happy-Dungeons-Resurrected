// SHA-256 of a byte array. Browsers offer their own only on https pages; these pages must also work from a file.
function sha256(bytes) {
  const K = [], H = [], isPrime = n => { for (let i = 2; i * i <= n; i++) if (n % i === 0) return false; return true; };
  const frac = x => ((x - Math.floor(x)) * 4294967296) | 0;
  for (let n = 2; K.length < 64; n++) if (isPrime(n)) { if (H.length < 8) H.push(frac(Math.sqrt(n))); K.push(frac(Math.cbrt(n))); }
  const n = bytes.length, m = new Uint8Array(((n + 72) >> 6) << 6), v = new DataView(m.buffer), w = new Int32Array(64);
  m.set(bytes); m[n] = 128; v.setUint32(m.length - 4, n * 8);
  const r = (x, k) => (x >>> k) | (x << (32 - k));
  for (let at = 0; at < m.length; at += 64) {
    for (let i = 0; i < 64; i++) {
      if (i < 16) { w[i] = v.getInt32(at + 4 * i); continue; }
      const a = w[i - 15], b = w[i - 2];
      w[i] = w[i - 16] + w[i - 7] + (r(a, 7) ^ r(a, 18) ^ (a >>> 3)) + (r(b, 17) ^ r(b, 19) ^ (b >>> 10));
    }
    let [a, b, c, d, e, f, g, h] = H;
    for (let i = 0; i < 64; i++) {
      const t1 = (h + (r(e, 6) ^ r(e, 11) ^ r(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i]) | 0;
      const t2 = ((r(a, 2) ^ r(a, 13) ^ r(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
      h = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
    }
    [a, b, c, d, e, f, g, h].forEach((x, i) => { H[i] = (H[i] + x) | 0; });
  }
  const out = new Uint8Array(32), o = new DataView(out.buffer);
  H.forEach((x, i) => o.setInt32(4 * i, x));
  return out;
}
const utf8 = s => new TextEncoder().encode(s);
const hex = b => Array.from(b, x => x.toString(16).padStart(2, "0")).join("");
const unhex = s => new Uint8Array((s.match(/../g) || []).map(x => parseInt(x, 16)));
const join = (...parts) => { const o = new Uint8Array(parts.reduce((n, p) => n + p.length, 0)); let i = 0;
  for (const p of parts) { o.set(p, i); i += p.length; } return o; };
const u64 = n => { const b = new Uint8Array(8); new DataView(b.buffer).setBigUint64(0, BigInt(n), true); return b; };
// The key the online server knows a player by, made from the account file (hd_online.py account_key).
const accountKey = (base, secret) => sha256(utf8("HDPS4 online key v1\0" + base + "." + secret));
// Reads happydungeons_identity.json or winDurango.json; throws a sentence for the player when it is neither.
function readAccount(text) {
  let a;
  try { a = JSON.parse(text.replace(/^\uFEFF/, "").replace(/("xuidBase"\s*:\s*)(\d+)/, '$1"$2"')); }
  catch (e) { throw new Error("This is not an account file: it cannot be read."); }
  const base = String((a && a.xuidBase) || ""), secret = String((a && a.secret) || "");
  if (!/^[1-9]\d{0,18}$/.test(base) || !/^[0-9a-fA-F]{16,128}$/.test(secret))
    throw new Error("This file has no Happy Dungeons account in it. Choose happydungeons_identity.json or winDurango.json.");
  const name = String(a.gamertag || a.Gamertag || "").replace(/[^\x20-\x7e]/g, "").trim().slice(0, 16);
  return { base, secret, name };
}
