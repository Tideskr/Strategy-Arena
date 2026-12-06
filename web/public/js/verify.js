/**
 * Client-side Ed25519 helper verifier (Web Crypto) and CLI verification command builder.
 * Mirrors protocol rules in PROTOCOL.md & arena/signing.py.
 */

const SPKI_PREFIX_HEX = '302a300506032b6570032100';
const HEX64_RE = /^[a-f0-9]{64}$/;

function toHex(bytes) {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

function b64urlEncode(bytes) {
  let binary = '';
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function b64urlDecode(input, maxBytes) {
  if (typeof input !== 'string' || input.length % 4 === 1 || !/^[A-Za-z0-9_-]+$/.test(input)) {
    throw new Error('base64url 编码格式无效');
  }
  if (input.length > Math.ceil((maxBytes * 4) / 3)) {
    throw new Error('base64url 数据超出协议上限');
  }
  const padded = input.replace(/-/g, '+').replace(/_/g, '/');
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  if (bytes.length > maxBytes || b64urlEncode(bytes) !== input) {
    throw new Error('base64url 非规范编码');
  }
  return bytes;
}

export function buildCliVerifyCommand(day) {
  const safeDay = typeof day === 'string' && /^20\d{2}-\d{2}-\d{2}$/.test(day) ? day : 'YYYY-MM-DD';
  return `python -m arena.signing verify --key trusted-arena-key.json --day ${safeDay} arena-${safeDay}.json`;
}

/**
 * Parse either the exported public key JSON document or a raw 44-byte base64url SPKI string.
 */
function parsePublicKeyInput(rawText) {
  const trimmed = rawText.trim();
  if (!trimmed) {
    throw new Error('请先粘贴独立渠道获取的 Ed25519 公钥 JSON 或 SPKI');
  }

  let spki = trimmed;
  let declaredKeyId = null;

  if (trimmed.startsWith('{')) {
    let doc;
    try {
      doc = JSON.parse(trimmed);
    } catch {
      throw new Error('公钥 JSON 解析失败，请检查格式');
    }
    if (!doc || typeof doc !== 'object' || Array.isArray(doc)) {
      throw new Error('公钥 JSON 必须是一个对象');
    }
    if (doc.algorithm && doc.algorithm !== 'Ed25519') {
      throw new Error('算法不匹配：仅支持 Ed25519');
    }
    if (typeof doc.spki !== 'string') {
      throw new Error('公钥 JSON 缺少 spki 字段');
    }
    spki = doc.spki.trim();
    if (typeof doc.key_id === 'string') {
      declaredKeyId = doc.key_id.trim();
    }
  }

  const der = b64urlDecode(spki, 44);
  if (der.length !== 44 || toHex(der.slice(0, 12)) !== SPKI_PREFIX_HEX) {
    throw new Error('不是合法的 44 字节 Ed25519 DER SPKI 公钥');
  }

  return { der, declaredKeyId };
}

function sameJson(a, b) {
  if (a === b) return true;
  if (Array.isArray(a) || Array.isArray(b)) {
    return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => sameJson(v, b[i]));
  }
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object') return false;
  const keys = Object.keys(a);
  return keys.length === Object.keys(b).length && keys.every((key) => Object.hasOwn(b, key) && sameJson(a[key], b[key]));
}

/**
 * Verify a proof against a supplied public key and, if provided, the displayed snapshot.
 */
export async function verifyProofInBrowser(proof, rawKeyInput, expectedDay, expectedSnapshot) {
  if (!globalThis.crypto?.subtle) {
    throw new Error('当前浏览器环境不支持 Web Crypto API，请改用离线 CLI 验证');
  }
  if (!proof || proof.algorithm !== 'Ed25519' || !HEX64_RE.test(proof.key_id || '')) {
    throw new Error('当日签名信封缺失或格式无效');
  }

  const { der, declaredKeyId } = parsePublicKeyInput(rawKeyInput);
  const computedKeyId = toHex(new Uint8Array(await crypto.subtle.digest('SHA-256', der)));

  if (declaredKeyId && declaredKeyId !== computedKeyId) {
    throw new Error('公钥 JSON 中的 key_id 与 spki 实际指纹不一致');
  }
  if (computedKeyId !== proof.key_id) {
    throw new Error('公钥指纹与当日签名信封的 key_id 不匹配');
  }

  const payloadBytes = b64urlDecode(proof.payload, 8192);
  const signatureBytes = b64urlDecode(proof.signature, 64);
  if (signatureBytes.length !== 64) {
    throw new Error('Ed25519 签名长度必须为 64 字节');
  }

  let cryptoKey;
  try {
    cryptoKey = await crypto.subtle.importKey('spki', der, { name: 'Ed25519' }, false, ['verify']);
  } catch {
    throw new Error('浏览器暂不支持 Web Crypto Ed25519，请使用离线 CLI 验证');
  }

  const ok = await crypto.subtle.verify('Ed25519', cryptoKey, signatureBytes, payloadBytes);
  if (!ok) {
    throw new Error('签名校验失败：载荷与签名不匹配');
  }

  const decoded = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(payloadBytes));
  if (decoded.protocol !== 'strategy-arena/v2' || decoded.status !== 'published') {
    throw new Error('签名载荷协议版本或状态不符合预期');
  }
  if (expectedDay && decoded.day !== expectedDay) {
    throw new Error(`签名日期不匹配：载荷为 ${decoded.day}，预期 ${expectedDay}`);
  }
  if (expectedSnapshot) {
    const fields = ['status', 'groups', 'rounds', 'seed_count', 'aggregation', 'seeds', 'manifest'];
    if (!fields.every((field) => sameJson(decoded[field], expectedSnapshot[field]))) {
      throw new Error('签名载荷中的榜单参数、种子或评测清单与页面当前展示数据不一致');
    }
    const expectedRows = expectedSnapshot.rows;
    const signedRows = Array.isArray(decoded.rows) ? decoded.rows : [];
    const same = Array.isArray(expectedRows) && signedRows.length === expectedRows.length && signedRows.every((r, idx) => {
      const e = expectedRows[idx];
      return e && r.group === e.group && r.rank === e.rank && r.score === e.score
        && (r.name ?? null) === (e.name ?? null)
        && (r.ref_score ?? null) === (e.ref_score ?? null)
        && (r.ref_opp_score ?? null) === (e.ref_opp_score ?? null);
    });
    if (!same) {
      throw new Error('签名载荷中的榜单行与页面当前展示数据不一致');
    }
  }

  return {
    day: decoded.day,
    groups: decoded.groups,
    keyId: computedKeyId,
  };
}
