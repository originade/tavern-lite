(async function () {
  const { App, applyDocumentTheme, applyHostStyleVariables } = window.__MCP_APPS__ || {};
  const app = new App({ name: 'Tavern-Lite', version: '0.3.0' }, {});

  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  const state = {
    data: null,
    openDrawer: null, // 'lore' | 'sheets' | 'director' | 'oracles' | 'settings' | null
    scenario: null,
    pinnedToolScenario: null,
    hostReady: false,
    autoRenameChat: true,
    sessionFile: null,
    loreCat: 'all',
    showSecrets: false,
    searchResults: null,
    drawerEntry: null,
    drawerEditing: false,
    localRolls: [],
    canSendMessage: false,
    canUpdateContext: false,
    lastSnapshotKey: null,
    lastRenderedTurnsKey: null,
    awaitingNarrator: false,
    awaitingStartedAt: 0,
    awaitingUntil: 0,
    awaitingBaselineKey: null,
    pollInFlight: false,
    theme: 'dark',
    colorOverrides: {},
    editingTurnIndex: null,
    confirmDeleteTurnIndex: null,
    swipeCache: {}, // turnIndex -> { takes: [...], pos: 0 }
    backdropCache: {}, // "slug::file::mtime" -> dataUri
    backdropInFlight: {},
    backdropHidden: false,
    loadedBackdropKey: null,
    portraitCache: {}, // "slug::castSlug::mtime" -> dataUri
    portraitInFlight: {},
    turnImageCache: {}, // "slug::file::mtime" -> dataUri
    turnImageInFlight: {},
    lightbox: null, // { items: [...], index: 0 }
    openTokenTurns: {}, // turnIndex -> true
    showTelemetry: (() => { try { return window.localStorage?.getItem('tavern.showTelemetry') === '1'; } catch { return false; } })(),
    directOpen: false,
    activeTab: 'story', // 'story' | 'map'
    openHudPopover: null, // 'scene' | 'present' | 'hereNow' | 'needs' | 'economy' | null
    gmReveal: false,
    mapImageCache: {}, // "slug::scope::file::mtime" -> dataUri
    mapImageInFlight: {},
    pendingForceTravel: null, // { destination, room, message }
    selectedMapVenueId: null,
    selectedMapRoomId: null,
    mapView: 'city', // 'city' | 'local'
    activeLocalVenueId: null,
    mapListOpen: false,
    mapMenuOpen: false,
    mapEditPins: false,
    mapQuickAdd: null, // { x, y, venueId } | null
    isDraggingPin: false,
    mapCameras: {}, // "slug::city" | "slug::local::vid" -> { scale, tx, ty, aspect, initialized, fitMode }
    mapAspectCache: {}, // "slug::file::mtime" -> naturalWidth / naturalHeight
    mapResizeObserver: null,
    isPanningMap: false,
    suppressStageClickUntil: 0,
    phoneOpen: false,
    phoneTab: 'contacts', // 'contacts' | 'messages' | 'bank' | 'calendar' | 'feed'
    phoneContactQuery: '',
    /* --- Life-Sim Phone Texts (#9) --- */
    phoneActiveThreadSlug: null, // null | npc_slug
    phoneNewTextPickerOpen: false,
    phoneTextDrafts: {}, // npc_slug -> draft string
    phoneSendingText: false,
    /* --- Life-Sim Phone Feed (#10) --- */
    phoneFeedDraft: '',
    phoneFeedPosting: false,
    phoneFeedMarkingSeen: false,
  };

  const DIALOGUE_PALETTE = [
    { name: 'Sky',        dark: '#7cc4fa', light: '#0b66c3' },
    { name: 'Amber',      dark: '#f2b968', light: '#9a5400' },
    { name: 'Rose',       dark: '#f48fb1', light: '#b52b65' },
    { name: 'Mint',       dark: '#6ee7b7', light: '#0d7550' },
    { name: 'Violet',     dark: '#c4a5ff', light: '#683cc0' },
    { name: 'Teal',       dark: '#5eead4', light: '#0b7175' },
    { name: 'Terracotta', dark: '#f59e7a', light: '#b64418' },
    { name: 'Periwinkle', dark: '#93b4ff', light: '#2b52b5' },
    { name: 'Emerald',    dark: '#34d399', light: '#047857' },
    { name: 'Slate',      dark: '#94a3b8', light: '#475569' },
  ];
  const NAMED_COLOR_ALIASES = {
    crimson:  { dark: '#f87171', light: '#b91c1c' },
    ruby:     { dark: '#f87171', light: '#b91c1c' },
    red:      { dark: '#f87171', light: '#b91c1c' },
    coral:    { dark: '#fb923c', light: '#c2410c' },
    peach:    { dark: '#fdba74', light: '#c2410c' },
    orange:   { dark: '#fb923c', light: '#9a3412' },
    copper:   { dark: '#f59e7a', light: '#9a3412' },
    bronze:   { dark: '#e9a96b', light: '#854d0e' },
    gold:     { dark: '#facc15', light: '#a16207' },
    yellow:   { dark: '#fde047', light: '#a16207' },
    jade:     { dark: '#4ade80', light: '#15803d' },
    green:    { dark: '#4ade80', light: '#15803d' },
    olive:    { dark: '#a3e635', light: '#3f6212' },
    cyan:     { dark: '#22d3ee', light: '#0e7490' },
    aqua:     { dark: '#22d3ee', light: '#0e7490' },
    sapphire: { dark: '#60a5fa', light: '#1d4ed8' },
    blue:     { dark: '#60a5fa', light: '#1d4ed8' },
    indigo:   { dark: '#818cf8', light: '#4338ca' },
    lavender: { dark: '#d8b4fe', light: '#7e22ce' },
    lilac:    { dark: '#d8b4fe', light: '#7e22ce' },
    purple:   { dark: '#c084fc', light: '#7e22ce' },
    pink:     { dark: '#f9a8d4', light: '#be185d' },
    silver:   { dark: '#cbd5e1', light: '#475569' },
    gray:     { dark: '#94a3b8', light: '#475569' },
    grey:     { dark: '#94a3b8', light: '#475569' },
  };

  function isValidCssColor(val) {
    const s = String(val || '').trim();
    if (!s) return false;
    // Strict character allowlist: blocks quotes, semicolons, angle brackets, backslashes, and CSS url()/expression()
    if (!/^[#a-zA-Z0-9(),.% -]{1,48}$/.test(s) || /\b(?:url|expression|var)\s*\(/i.test(s)) return false;
    if (/^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/.test(s)) return true;
    try {
      if (typeof CSS !== 'undefined' && typeof CSS.supports === 'function') {
        return CSS.supports('color', s);
      }
      const opt = new Option().style;
      opt.color = s;
      return opt.color !== '';
    } catch {
      return false;
    }
  }

  let _colorCanvasCtx = null;
  function colorToHex(cssColor) {
    const s = String(cssColor || '').trim();
    if (/^#[0-9a-fA-F]{6}$/.test(s)) return s.toLowerCase();
    if (/^#[0-9a-fA-F]{3}$/.test(s)) {
      return ('#' + s[1] + s[1] + s[2] + s[2] + s[3] + s[3]).toLowerCase();
    }
    if (!isValidCssColor(s)) return '#7cc4fa';
    try {
      if (!_colorCanvasCtx) {
        const cv = document.createElement('canvas');
        cv.width = 1;
        cv.height = 1;
        _colorCanvasCtx = cv.getContext('2d');
      }
      if (_colorCanvasCtx) {
        _colorCanvasCtx.fillStyle = '#7cc4fa';
        _colorCanvasCtx.fillStyle = s;
        const norm = String(_colorCanvasCtx.fillStyle || '');
        if (/^#[0-9a-fA-F]{6}$/.test(norm)) return norm.toLowerCase();
      }
    } catch {}
    return '#7cc4fa';
  }
  const HONORIFICS = new Set(['mr', 'mrs', 'ms', 'miss', 'dr', 'prof', 'sir', 'lady', 'lord', 'captain', 'officer', 'coach']);
  const OBJECT_PREPS = /\b(?:from|to|at|toward|towards|beside|behind|past|with|about|for|of|near|against|over|into|between|around|across|opposite|by|like|than|without|watches?|watching|watched|meets?|meeting|met|sees?|seeing|saw|eyes?|eyeing|ignores?|ignoring|ignored|mentions?|mentioning|mentioned|tells?|telling|told|asks?|asking|asked|teases?|teasing|teased|nudges?|nudging|nudged|passes?|passing|passed|hands?|handing|handed|faces?|facing|faced|checks?|checking|checked|calls?|calling|called|texts?|texting|texted|leaves?|leaving|left|follows?|following|followed|pulls?|pulling|pulled|gives?|giving|gave|shows?|showing|showed|hears?|hearing|heard)\s+$/i;

  const DEFAULT_CRAFT_MODULES = [
    { name: 'prose-anti-slop',   label: 'Prose Anti-Slop',         description: 'Ban tricolons, apophasis, litotes, hedging, em-dash chains & pronoun loops in narration' },
    { name: 'sensory-dedup',     label: '3-Turn Sensory Dedup',    description: 'Do not recycle props, tics, or ambient cues from the prior 3 turns' },
    { name: 'banned-cliches',    label: 'Banned Clichés',          description: 'Strip stock AI micro-tells (breath hitches, jaw clenches, a beat, etc.)' },
    { name: 'anti-parrot',       label: 'Anti-Parrot & Checklist', description: 'NPCs respond to meaning without echoing lines or checklist-answering every clause' },
    { name: 'dialogue-voice',    label: 'Dialogue Idiolect',       description: '30-50% spoken dialogue in active scenes with distinct character rhythms & natural endings' },
    { name: 'strict-epistemics', label: 'Strict Epistemics',       description: 'Line-of-sight & wall acoustics, zero mind-reading, grounded new-NPC naming' },
  ];

  // --- Cast color & dialogue highlighter ---
  function resolveCastColorMeta(castItem, index) {
    const mode = state.theme === 'light' ? 'light' : 'dark';
    const autoSwatch = DIALOGUE_PALETTE[index % DIALOGUE_PALETTE.length];
    const override = state.colorOverrides[castItem.slug];
    const rawCandidate = override !== undefined ? override : castItem.color;
    if (rawCandidate !== undefined && rawCandidate !== null && String(rawCandidate).trim() !== '') {
      if (typeof rawCandidate === 'number') {
        const sw = DIALOGUE_PALETTE[rawCandidate % DIALOGUE_PALETTE.length];
        return { color: sw[mode], paletteName: sw.name, isAuto: false, rawColor: sw.name };
      }
      const trimmed = String(rawCandidate).trim();
      const low = trimmed.toLowerCase();
      const named = DIALOGUE_PALETTE.find((p) => p.name.toLowerCase() === low);
      if (named) {
        return { color: named[mode], paletteName: named.name, isAuto: false, rawColor: named.name };
      }
      const byHex = DIALOGUE_PALETTE.find((p) => p.dark.toLowerCase() === low || p.light.toLowerCase() === low);
      if (byHex) {
        return { color: byHex[mode], paletteName: byHex.name, isAuto: false, rawColor: trimmed };
      }
      if (NAMED_COLOR_ALIASES[low]) {
        return { color: NAMED_COLOR_ALIASES[low][mode], paletteName: null, isAuto: false, rawColor: trimmed };
      }
      if (isValidCssColor(trimmed)) {
        return { color: trimmed, paletteName: null, isAuto: false, rawColor: trimmed };
      }
    }
    return { color: autoSwatch[mode], paletteName: autoSwatch.name, isAuto: true, rawColor: null };
  }

  function resolveCastColor(castItem, index) {
    return resolveCastColorMeta(castItem, index).color;
  }

  function buildCastRegistry(castList) {
    const ordered = [...(castList || [])].sort((a, b) => {
      if (a.type === 'pc' && b.type !== 'pc') return -1;
      if (b.type === 'pc' && a.type !== 'pc') return 1;
      return String(a.slug).localeCompare(String(b.slug));
    });
    const bySlug = {};
    const matchers = [];
    let pcEntry = null;
    ordered.forEach((c, idx) => {
      const cMeta = resolveCastColorMeta(c, idx);
      const entry = {
        ...c,
        _colorIdx: idx % DIALOGUE_PALETTE.length,
        color: cMeta.color,
        _paletteName: cMeta.paletteName,
        _isAuto: cMeta.isAuto,
        _rawColor: cMeta.rawColor,
      };
      bySlug[c.slug] = entry;
      if (c.type === 'pc' && !pcEntry) pcEntry = entry;
      const rawNames = [c.name, ...(Array.isArray(c.aliases) ? c.aliases : [])].filter(Boolean);
      const tokens = new Set();
      rawNames.forEach((n) => {
        const clean = String(n).trim();
        if (clean.length >= 2) tokens.add(clean);
        clean.split(/\s+/).forEach((part) => {
          const stripped = part.replace(/[^A-Za-z'-]/g, '');
          if (stripped.length >= 3 && !HONORIFICS.has(stripped.toLowerCase())) tokens.add(stripped);
        });
      });
      tokens.forEach((tok) => {
        const escaped = tok.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        matchers.push({ slug: c.slug, entry, len: tok.length, regex: new RegExp(`\\b${escaped}(?:'s|’s)?\\b`, 'gi') });
      });
    });
    matchers.sort((a, b) => b.len - a.len);
    return { ordered, bySlug, matchers, pcEntry };
  }

  function findSpeakerInText(text, registry, { allowPc = false, preferLast = false, allowObjectFallback = false, presentSlugs = null } = {}) {
    if (!text) return null;
    const hits = [];
    for (const m of registry.matchers) {
      if (!allowPc && m.entry.type === 'pc') continue;
      m.regex.lastIndex = 0;
      let match;
      while ((match = m.regex.exec(text)) !== null) {
        const before = text.slice(Math.max(0, match.index - 28), match.index);
        hits.push({ idx: match.index, end: match.index + match[0].length, entry: m.entry, isObject: OBJECT_PREPS.test(before), len: m.len });
      }
    }
    if (!hits.length) return null;
    hits.sort((a, b) => a.idx - b.idx || b.len - a.len);
    const deduped = [];
    for (const h of hits) {
      if (deduped.length && h.idx < deduped[deduped.length - 1].end) continue;
      deduped.push(h);
    }
    const subjects = deduped.filter((h) => !h.isObject);
    let pool = subjects.length ? subjects : (allowObjectFallback ? deduped : []);
    if (!pool.length) return null;
    if (presentSlugs && presentSlugs.size) {
      const presentPool = pool.filter((h) => presentSlugs.has(h.entry.slug));
      if (presentPool.length) pool = presentPool;
    }
    return preferLast ? pool[pool.length - 1].entry : pool[0].entry;
  }

  function findSpeakerInNarration(text, registry, opts = {}) {
    if (!text) return null;
    const sentences = String(text).split(/(?<=[.!?])\s+/).map((s) => s.trim()).filter(Boolean);
    for (let i = sentences.length - 1; i >= 0; i--) {
      const found = findSpeakerInText(sentences[i], registry, opts);
      if (found) return found;
    }
    return null;
  }

  function findPostQuoteSpeaker(nextText, registry, requireSpeechVerb = false) {
    if (!nextText) return null;
    const lead = nextText.match(/^\s*,?\s*/);
    const offset = lead ? lead[0].length : 0;
    const rest = nextText.slice(offset);
    if (!rest) return null;
    const SPEECH_VERB_RE = /^\s+(?:(?:quietly|softly|dryly|lightly|coolly|smoothly|evenly|flatly|calmly|sharply|warmly|archly|wryly|slowly|quickly|briefly)\s+)?(?:says?|asks?|adds?|mutters?|murmurs?|replies?|laughs?|sighs?|whispers?|calls?|teases?|offers?|notes?|remarks?|echoes?|confirms?|drawls?|shoots?|snaps?|counters?|interjects?|quips?|deadpans?|chuckles?|scoffs?|snorts?|instructs?|explains?|repeats?|continues?|finishes?|cuts?|muses?|retorts?|answers?|prompts?|corrects?|protests?|admits?|concedes?|warns?|agrees?|grins?|smirks?)\b/;
    // Match a cast name immediately at the start of the post-quote tag
    for (const m of registry.matchers) {
      if (m.entry.type === 'pc') continue;
      m.regex.lastIndex = 0;
      const match = m.regex.exec(rest);
      if (match && match.index === 0) {
        const after = rest.slice(match[0].length);
        if (requireSpeechVerb ? SPEECH_VERB_RE.test(after) : /^\s+[a-z]/.test(after)) return m.entry;
      }
    }
    // Also support inverted tags like `"Hello," says Alice`
    const inv = rest.match(/^(?:says?|asks?|adds?|mutters?|murmurs?|replies?|laughs?|sighs?|whispers?|calls?|teases?|offers?|notes?|remarks?|echoes?|confirms?|drawls?)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\b/);
    if (inv) return findSpeakerInText(inv[1], registry, { allowObjectFallback: true });
    return null;
  }

  function renderInlineMd(escapedText) {
    return escapedText
      .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
  }

  function renderSmsBlock(headerMeta, bodyText, isPlayerTurn, registry) {
    const meta = String(headerMeta || '').trim();
    let contactRaw = '';
    let timeStr = '';
    if (meta) {
      const splitSep = meta.split(/\s*[·|—–]\s*/);
      if (splitSep.length >= 2) {
        contactRaw = splitSep[0].trim();
        timeStr = splitSep.slice(1).join(' · ').trim();
      } else {
        const trailingTime = meta.match(/^(.*?)\s+(\d{1,2}:\d{2}(?:\s*[APap][Mm])?)$/);
        if (trailingTime) {
          contactRaw = trailingTime[1].trim();
          timeStr = trailingTime[2].trim();
        } else if (/^\d{1,2}:\d{2}(?:\s*[APap][Mm])?$/.test(meta)) {
          timeStr = meta;
        } else {
          contactRaw = meta;
        }
      }
    }

    const pcName = (registry.pcEntry?.name || 'player').toLowerCase();
    const pcFirst = pcName.split(/\s+/)[0];
    const isPcLabel = (lbl) => {
      const low = String(lbl || '').trim().toLowerCase();
      if (!low) return false;
      return low === 'me' || low === 'you' || low === 'player' || low === pcName || low === pcFirst;
    };

    const headerEntry = contactRaw ? findSpeakerInText(contactRaw, registry, { allowPc: true, allowObjectFallback: true }) : null;
    const defaultIsOut = isPlayerTurn || (contactRaw ? isPcLabel(contactRaw) : false);
    const defaultSpeakerName = headerEntry?.name || contactRaw || (defaultIsOut ? (registry.pcEntry?.name || 'You') : 'Text');

    const rawLines = String(bodyText || '').split('\n').map((l) => l.trim()).filter(Boolean);
    if (!rawLines.length) return '';

    const items = rawLines.map((line) => {
      // Check for reaction line: [liked "..."] / [reacted ...] / [loved "..."]
      const reactM = line.match(/^\[(reacted|liked|loved|laughed at|emphasized|questioned)([^\]]*)\]$/i);
      if (reactM) {
        return { kind: 'reaction', text: `${reactM[1]}${reactM[2]}`.trim(), side: defaultIsOut ? 'out' : 'in', senderName: defaultSpeakerName, entry: headerEntry };
      }

      // Check for explicit Speaker: message prefix (avoid matching URLs or timestamps like 8:00)
      let senderName = defaultSpeakerName;
      let side = defaultIsOut ? 'out' : 'in';
      let entry = headerEntry;
      let text = line;

      const spkM = line.match(/^([A-Za-z][A-Za-z0-9._' -]{0,22}):\s+(.+)$/);
      if (spkM && !/^https?$/i.test(spkM[1]) && !/^(photo|image|selfie|voice note|audio|video)$/i.test(spkM[1].trim())) {
        const cand = spkM[1].trim();
        const found = findSpeakerInText(cand, registry, { allowPc: true, allowObjectFallback: true });
        if (isPcLabel(cand)) {
          side = 'out';
          senderName = registry.pcEntry?.name || cand;
          entry = registry.pcEntry;
          text = spkM[2].trim();
        } else if (found || cand.split(/\s+/).length <= 2) {
          side = 'in';
          senderName = found?.name || cand;
          entry = found || null;
          text = spkM[2].trim();
        }
      }

      // Check for media attachment inside text: [photo: ...], [image: ...], [selfie: ...], [voice note: ...], [video: ...]
      const mediaM = text.match(/^\[(photo|image|selfie|pic|voice note|audio|video)\s*:\s*([^\]]+)\]$/i);
      if (mediaM) {
        const rawKind = mediaM[1].toLowerCase();
        const isVoice = rawKind === 'voice note' || rawKind === 'audio';
        const isVideo = rawKind === 'video';
        return {
          kind: 'media',
          mediaIcon: isVoice ? '🎙️' : (isVideo ? '🎬' : '📷'),
          mediaLabel: isVoice ? 'Voice Note' : (isVideo ? 'Video' : 'Photo'),
          text: mediaM[2].trim(),
          side,
          senderName,
          entry,
        };
      }

      return { kind: 'bubble', text, side, senderName, entry };
    });

    const hasIncoming = items.some((it) => it.side === 'in');
    const allOutgoing = !hasIncoming;
    const distinctIncoming = new Set(items.filter((it) => it.side === 'in').map((it) => it.senderName));
    const showPerBubbleSender = distinctIncoming.size > 1;

    // Resolve header contact for incoming threads
    let hdrEntry = headerEntry && headerEntry.type !== 'pc' ? headerEntry : null;
    if (!hdrEntry) {
      const firstIn = items.find((it) => it.side === 'in' && it.entry);
      if (firstIn) hdrEntry = firstIn.entry;
    }
    const hdrName = distinctIncoming.size > 1
      ? [...distinctIncoming].join(', ')
      : (hdrEntry?.name || (!isPcLabel(contactRaw) && contactRaw) || items.find((it) => it.side === 'in')?.senderName || 'Messages');
    const hdrColor = hdrEntry?.color || 'var(--accent)';
    const hdrInitial = (hdrName || '?').trim().charAt(0).toUpperCase();
    const hdrSlug = hdrEntry?.slug || '';

    const headerHtml = allOutgoing ? '' : `
      <div class="sms-header">
        <span class="sms-avatar" style="background:${hdrColor}"${hdrSlug ? ` data-sms-slug="${esc(hdrSlug)}"` : ''}>${esc(hdrInitial)}</span>
        <span class="sms-contact" style="color:${hdrColor}">${esc(hdrName)}</span>
        <span class="sms-sub">
          ${timeStr ? `<span>${esc(timeStr)}</span>` : ''}
          <span class="sms-pill">Messages</span>
        </span>
      </div>`;

    const rowsHtml = items.map((it, idx) => {
      const prev = idx > 0 ? items[idx - 1] : null;
      const next = idx + 1 < items.length ? items[idx + 1] : null;
      const samePrev = prev && prev.side === it.side && prev.senderName === it.senderName && prev.kind === 'bubble' && it.kind === 'bubble';
      const sameNext = next && next.side === it.side && next.senderName === it.senderName && next.kind === 'bubble' && it.kind === 'bubble';
      const gapTop = prev && (prev.side !== it.side || prev.senderName !== it.senderName) ? ' gap-top' : '';

      if (it.kind === 'reaction') {
        return `<div class="sms-row ${it.side}"><span class="sms-reaction">${esc(it.text)}</span></div>`;
      }
      const senderTag = (showPerBubbleSender && it.side === 'in' && (!prev || prev.senderName !== it.senderName))
        ? `<span class="sms-sender-tag" style="color:${it.entry?.color || 'var(--muted)'}">${esc(it.senderName)}</span>`
        : '';

      if (it.kind === 'media') {
        return `<div class="sms-row ${it.side}${gapTop}">${senderTag}<div class="sms-media"><span class="sms-media-head">${it.mediaIcon} ${esc(it.mediaLabel)}</span><span>${renderInlineMd(esc(it.text))}</span></div></div>`;
      }

      let grp = '';
      if (samePrev && sameNext) grp = ' grp-mid';
      else if (samePrev) grp = ' grp-last';
      else if (sameNext) grp = ' grp-first';

      return `<div class="sms-row ${it.side}${gapTop}">${senderTag}<div class="sms-bubble ${it.side}${grp}">${renderInlineMd(esc(it.text))}</div></div>`;
    }).join('');

    const statusHtml = allOutgoing
      ? `<div class="sms-status">${timeStr ? `${esc(timeStr)} · ` : ''}Delivered</div>`
      : '';

    return `<div class="sms-thread${allOutgoing ? ' sms-outgoing-only' : ''}">${headerHtml}<div class="sms-stack">${rowsHtml}${statusHtml}</div></div>`;
  }

  function formatProseSegment(rawText, isPlayer, registry, speakerRef) {
    const paragraphs = String(rawText || '').split(/\n{2,}/);
    const quoteRe = /("[^"\n]+"|“[^”\n]+”)/g;

    return paragraphs.map((para) => {
      const trimmed = para.trim();
      if (!trimmed) return '';
      if (isPlayer) {
        const color = registry.pcEntry?.color || (state.theme === 'light' ? '#0b66c3' : '#7cc4fa');
        const label = registry.pcEntry?.name || 'Player';
        let out = '', lastIdx = 0, m;
        quoteRe.lastIndex = 0;
        while ((m = quoteRe.exec(trimmed)) !== null) {
          if (m.index > lastIdx) out += renderInlineMd(esc(trimmed.slice(lastIdx, m.index)));
          out += `<span class="dlg" style="color:${color}" title="${esc(label)}">${renderInlineMd(esc(m[0]))}</span>`;
          lastIdx = m.index + m[0].length;
        }
        if (lastIdx < trimmed.length) out += renderInlineMd(esc(trimmed.slice(lastIdx)));
        return `<p>${out}</p>`;
      }
      quoteRe.lastIndex = 0;
      const parts = [];
      let lastIdx = 0, m;
      while ((m = quoteRe.exec(trimmed)) !== null) {
        if (m.index > lastIdx) parts.push({ type: 'nar', text: trimmed.slice(lastIdx, m.index) });
        parts.push({ type: 'dlg', text: m[0] });
        lastIdx = m.index + m[0].length;
      }
      if (lastIdx < trimmed.length) parts.push({ type: 'nar', text: trimmed.slice(lastIdx) });
      if (!parts.some((p) => p.type === 'dlg')) {
        const mentioned = findSpeakerInNarration(trimmed, registry, { presentSlugs: speakerRef.presentSlugs });
        if (mentioned) speakerRef.active = mentioned;
        return `<p>${renderInlineMd(esc(trimmed))}</p>`;
      }
      let paraSpeaker = null, out = '';
      for (let i = 0; i < parts.length; i++) {
        const part = parts[i];
        if (part.type === 'nar') {
          const found = findSpeakerInNarration(part.text, registry, { presentSlugs: speakerRef.presentSlugs });
          if (found) { paraSpeaker = found; speakerRef.active = found; }
          out += renderInlineMd(esc(part.text));
        } else {
          const inner = part.text.slice(1, -1).trim();
          const prevText = i > 0 && parts[i - 1].type === 'nar' ? parts[i - 1].text : '';
          const isSign = (inner.length >= 4 && inner === inner.toUpperCase() && /[A-Z]/.test(inner))
            || /\b(?:labeled|titled|called|reads|marked|hand-lettered)\s+\*?\*?$/i.test(prevText)
            || (/^[a-z]/.test(inner) && !/[.!?]$/.test(inner) && /\b(?:at|on|with|for|of|the|a|an|his|her|your|my|their|this|that)\s+$/i.test(prevText));
          if (isSign) { out += renderInlineMd(esc(part.text)); continue; }
          const nextText = i + 1 < parts.length && parts[i + 1].type === 'nar' ? parts[i + 1].text.slice(0, 64) : '';
          const endsComma = /[,，]\s*$/.test(inner);
          const postTag = (!paraSpeaker || endsComma)
            ? findPostQuoteSpeaker(nextText, registry, Boolean(paraSpeaker && !endsComma))
            : null;
          if (postTag) { paraSpeaker = postTag; speakerRef.active = postTag; }
          const speaker = paraSpeaker || speakerRef.active;
          const color = speaker ? speaker.color : (state.theme === 'light' ? '#7c4a03' : '#e6c79c');
          out += `<span class="dlg" style="color:${color}"${speaker ? ` title="${esc(speaker.name)}"` : ''}>${renderInlineMd(esc(part.text))}</span>`;
        }
      }
      return `<p>${out}</p>`;
    }).filter(Boolean).join('');
  }

  function formatTurnBody(rawContent, role, registry, presentSlugs = null) {
    const isPlayer = String(role || '').toLowerCase() === 'player';
    const text = String(rawContent || '');
    const speakerRef = { active: isPlayer ? registry.pcEntry : null, presentSlugs };
    const smsFenceRe = /```(?:sms|imessage|text)(?:[ \t]+([^\n]*))?\n([\s\S]*?)```/gi;
    let html = '';
    let lastIdx = 0;
    let match;
    while ((match = smsFenceRe.exec(text)) !== null) {
      if (match.index > lastIdx) {
        html += formatProseSegment(text.slice(lastIdx, match.index), isPlayer, registry, speakerRef);
      }
      html += renderSmsBlock(match[1] || '', match[2] || '', isPlayer, registry);
      lastIdx = match.index + match[0].length;
    }
    if (lastIdx < text.length) {
      html += formatProseSegment(text.slice(lastIdx), isPlayer, registry, speakerRef);
    }
    return html;
  }

  async function setCastColor(slug, nextColor, displayName = null) {
    if (!state.scenario || !slug) return;
    const isReset = !nextColor || String(nextColor).toLowerCase() === 'auto';
    if (isReset) {
      delete state.colorOverrides[slug];
      const existing = (state.data?.active?.overview?.cast || []).find((c) => c.slug === slug);
      if (existing) existing.color = null;
    } else {
      state.colorOverrides[slug] = nextColor;
    }
    renderStory(false);
    renderSceneBanner();
    renderLore();
    renderSettings();

    const res = await callTool('ui_set_cast_color', {
      scenario: state.scenario,
      slug,
      color: isReset ? null : String(nextColor),
    });
    delete state.colorOverrides[slug];
    if (res?.ok && Array.isArray(res.cast) && state.data?.active?.overview) {
      state.data.active.overview.cast = res.cast;
      state.lastSnapshotKey = computeSnapshotKey(state.data);
      renderStory(false);
      renderSceneBanner();
      renderLore();
      renderSettings();
      const label = isReset ? 'Auto' : String(nextColor);
      showToast(`${displayName || slug}: ${label}`);
    }
  }

  async function cycleCastColor(castItem) {
    const castList = state.data?.active?.overview?.cast || [];
    const reg = buildCastRegistry(castList);
    const cur = reg.bySlug[castItem.slug];
    const curIdx = DIALOGUE_PALETTE.findIndex((p) => p.name === cur?._paletteName);
    const nextIdx = (curIdx >= 0 ? curIdx + 1 : ((cur?._colorIdx ?? 0) + 1)) % DIALOGUE_PALETTE.length;
    const nextPalette = DIALOGUE_PALETTE[nextIdx];
    await setCastColor(castItem.slug, nextPalette.name, castItem.name);
  }

  // --- SVG Helpers (Analog World Clock + Blades-style Radial Progress Clocks) ---
  function renderAnalogClockSvg(timeStr) {
    const m = String(timeStr || '').match(/(\d{1,2}):(\d{2})/);
    const hr = m ? (Number(m[1]) % 12) : 12;
    const mn = m ? Number(m[2]) : 0;
    const hrAngle = (hr + mn / 60) * 30;
    const mnAngle = mn * 6;
    const isNight = m ? (Number(m[1]) >= 19 || Number(m[1]) < 6) : false;
    const rim = isNight ? '#8ca8e8' : '#e6a85c';
    return `
      <circle cx="16" cy="16" r="13.5" fill="rgba(17,19,24,0.55)" stroke="${rim}" stroke-width="1.6" />
      <circle cx="16" cy="5.5" r="0.9" fill="currentColor" opacity="0.55"/>
      <circle cx="26.5" cy="16" r="0.9" fill="currentColor" opacity="0.55"/>
      <circle cx="16" cy="26.5" r="0.9" fill="currentColor" opacity="0.55"/>
      <circle cx="5.5" cy="16" r="0.9" fill="currentColor" opacity="0.55"/>
      <line x1="16" y1="16" x2="16" y2="9" stroke="currentColor" stroke-width="2" stroke-linecap="round" transform="rotate(${hrAngle.toFixed(1)} 16 16)" />
      <line x1="16" y1="16" x2="16" y2="6.5" stroke="${rim}" stroke-width="1.5" stroke-linecap="round" transform="rotate(${mnAngle.toFixed(1)} 16 16)" />
      <circle cx="16" cy="16" r="1.8" fill="${rim}" />
    `;
  }

  function renderRadialClockSvg(filled, segments) {
    const segs = Math.max(2, Number(segments || 4));
    const fill = Math.max(0, Math.min(segs, Number(filled || 0)));
    const cx = 20, cy = 20, r = 17;
    const wedges = [];
    for (let i = 0; i < segs; i++) {
      const a0 = (-90 + (i * 360) / segs) * (Math.PI / 180);
      const a1 = (-90 + ((i + 1) * 360) / segs) * (Math.PI / 180);
      const x0 = cx + r * Math.cos(a0), y0 = cy + r * Math.sin(a0);
      const x1 = cx + r * Math.cos(a1), y1 = cy + r * Math.sin(a1);
      const largeArc = (360 / segs) > 180 ? 1 : 0;
      const isFilled = i < fill;
      const col = isFilled ? (fill >= segs ? '#d9534f' : '#d97742') : 'rgba(128,128,128,0.14)';
      wedges.push(`<path d="M ${cx} ${cy} L ${x0.toFixed(2)} ${y0.toFixed(2)} A ${r} ${r} 0 ${largeArc} 1 ${x1.toFixed(2)} ${y1.toFixed(2)} Z" fill="${col}" stroke="var(--surface-1, #111318)" stroke-width="1.6"/>`);
    }
    return `<svg class="clock-svg" viewBox="0 0 40 40">${wedges.join('')}<circle cx="20" cy="20" r="17" fill="none" stroke="var(--accent-border)" stroke-width="1.2"/></svg>`;
  }

  // --- Primary View Tab Manager (Story vs. Life-Sim Map) ---
  function setHudPopover(name) {
    state.openHudPopover = state.openHudPopover === name ? null : name;
    syncSceneMenuPopover();
    renderSceneBanner();
  }
  function closeHudPopovers() {
    if (!state.openHudPopover) return;
    state.openHudPopover = null;
    syncSceneMenuPopover();
    renderSceneBanner();
  }
  function syncSceneMenuPopover() {
    const pop = $('sceneMenuPopover');
    const btn = $('btnSceneMenu');
    const open = state.openHudPopover === 'scene';
    if (pop) pop.style.display = open ? 'flex' : 'none';
    if (btn) btn.classList.toggle('active', open);

    const newPop = $('newScenarioPopover');
    const newBtn = $('btnNewScenario');
    const newOpen = state.openHudPopover === 'newScenario';
    if (newPop) newPop.style.display = newOpen ? 'flex' : 'none';
    if (newBtn) newBtn.classList.toggle('active', newOpen);
  }

  function setTab(tabName) {
    const next = tabName === 'map' ? 'map' : 'story';
    state.activeTab = next;
    const isMap = next === 'map';
    const storyEl = $('storyScroll');
    const dockEl = document.querySelector('.dock');
    const mapPanel = $('panelMap');
    const tabStoryBtn = $('tabStory');
    const tabMapBtn = $('tabMap');
    if (storyEl) storyEl.style.display = isMap ? 'none' : '';
    if (dockEl) dockEl.style.display = isMap ? 'none' : '';
    if (mapPanel) mapPanel.style.display = isMap ? 'flex' : 'none';
    if (tabStoryBtn) tabStoryBtn.classList.toggle('active', !isMap);
    if (tabMapBtn) tabMapBtn.classList.toggle('active', isMap);
    if (isMap) {
      setDrawer(null);
      closeHudPopovers();
      renderMap();
    }
  }

  // --- Drawer Manager ---
  function toggleDrawer(name) {
    const next = state.openDrawer === name ? null : name;
    setDrawer(next);
  }
  function setDrawer(name) {
    state.openDrawer = name;
    document.querySelectorAll('.slide-drawer').forEach((el) => {
      el.classList.toggle('open', el.id === `drawer-${name}`);
    });
    document.querySelectorAll('.nav-pill').forEach((b) => {
      b.classList.toggle('active', b.dataset.drawer === name);
    });
    $('drawerScrim').classList.toggle('open', Boolean(name));
    if (!name) closeEntryOverlay();
  }

  // --- Core state & polling ---
  function computeSnapshotKey(payload) {
    if (!payload) return '';
    const active = payload.active;
    if (!active) return `no-active:${(payload.scenarios || []).length}`;
    const turns = active.turns || [];
    const last = turns.length ? turns[turns.length - 1] : null;
    const ov = active.overview || {};
    return JSON.stringify({
      slug: active.slug,
      session: active.current_session,
      sessions: (active.sessions || []).length,
      tLen: turns.length,
      lastIdx: last?.index ?? 0,
      lastRole: last?.role ?? '',
      lastLen: (last?.content || '').length,
      lastTail: (last?.content || '').slice(-48),
      swipes: active.swipe_counts || {},
      metricsKey: Object.keys(active.turn_metrics || {}).length + ':' + (active.turn_metrics?.[String(last?.index)]?.total_tokens || 0),
      bd: active.backdrop_info?.file || null,
      bdMtime: active.backdrop_info?.mtime || null,
      bdAll: (active.backdrop_info?.all_backdrops || []).join(','),
      portraits: active.portraits_info || {},
      turnImages: active.turn_images || {},
      state: ov.state || null,
      features: ov.features || null,
      lifesimCfg: ov.lifesim_config?.modules || null,
      needs: (active.needs?.tracks || []).map((t) => [t.id, t.value, t.status, t.label]),
      economy: active.economy ? {
        cash: active.economy.cash,
        currency: active.economy.currency,
        nextBill: active.economy.next_bill ? [active.economy.next_bill.id, active.economy.next_bill.due_date, active.economy.next_bill.amount, active.economy.next_bill.status] : null,
        overdueCount: (active.economy.overdue_bills || []).length,
        jobs: (active.economy.jobs || []).map((j) => [j.id, j.title, j.pay, j.minutes]),
      } : null,
      simGmReveal: Boolean(active.sim?.gm_reveal),
      simMap: active.sim?.map ? {
        img: active.sim.map.map_image_file || active.sim.map.map_image || null,
        imgMtime: active.sim.map.map_image_mtime || null,
        cur: [active.sim.map.current?.location_id || null, active.sim.map.current?.room_id || null],
        locs: (active.sim.map.locations || []).map((l) => [
          l.id,
          Boolean(l.is_current),
          l.is_open,
          l.pin ? [l.pin.x, l.pin.y] : null,
          l.local_map_image_file || null,
          l.local_map_image_mtime || null,
          (l.rooms || []).map((r) => [r.id, Boolean(r.is_current), r.is_open, r.pin ? [r.pin.x, r.pin.y] : null, r.rect || null]),
        ]),
      } : null,
      simPresence: active.sim?.presence ? {
        gm: Boolean(active.sim.presence.gm_reveal),
        hidden: active.sim.presence.hidden_count || 0,
        here: (active.sim.presence.here_now || []).map((n) => [n.slug, n.room_id || null, n.activity || '', Boolean(n.same_room)]),
        locs: Object.entries(active.sim.presence.by_location || {}).map(([k, v]) => [k, v?.count || 0]),
      } : null,
      simPhone: active.sim?.phone ? {
        enabled: Boolean(active.sim.phone.enabled),
        gm: Boolean(active.sim.phone.gm_reveal),
        badges: active.sim.phone.badges || null,
        cash: active.sim.phone.bank?.cash ?? null,
        txCount: active.sim.phone.bank?.total_transactions ?? 0,
        calLen: (active.sim.phone.calendar || []).length,
        contactsKey: (active.sim.phone.contacts || []).map((c) => [c.slug, c.friendship, c.romance, c.whereabouts_status, c.whereabouts]),
        /* --- Life-Sim Phone Texts (#9) --- */
        textsKey: (active.sim.phone.texts?.threads || []).map((t) => [t.npc_slug, t.message_count, t.unread_count, t.last_timestamp]),
        /* --- Life-Sim Phone Feed (#10) --- */
        feedCount: active.sim.phone.feed?.total_count ?? 0,
        feedUnread: active.sim.phone.feed?.unread_count ?? 0,
        feedLatestId: active.sim.phone.feed?.posts?.[0]?.id ?? null,
      } : null,
      craftPacks: ov.craft_packs || null,
      craftMods: ov.craft_modules || null,
      anLen: (ov.authors_note || '').length,
      sheets: (ov.sheets || []).map((s) => [s.slug, s.tracks, s.conditions]),
      cast: (ov.cast || []).map((c) => [c.slug, c.mood, c.location, c.color || '']),
      chatPrefs: payload.chat_prefs || null,
      hookEvents: active.hook_monitor?.total_events || 0,
    });
  }

  function markAwaitingNarrator() {
    state.awaitingNarrator = true;
    state.awaitingStartedAt = Date.now();
    state.awaitingUntil = Date.now() + 120000;
    state.awaitingBaselineKey = state.lastSnapshotKey;
    renderStory(true);
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = $('toast');
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), 2400);
  }

  async function callTool(name, args) {
    try {
      const res = await app.callServerTool({ name, arguments: args || {} });
      if (res?.isError) {
        showToast(res?.content?.[0]?.text || 'Tool call failed');
        return null;
      }
      return res?.structuredContent ?? null;
    } catch (err) {
      showToast(err?.message || String(err));
      return null;
    }
  }

  async function refreshDashboard(opts = {}) {
    if (opts.silent && state.pollInFlight) return;
    state.pollInFlight = true;
    try {
      const payload = await callTool('ui_load_dashboard', {
        scenario: opts.scenario !== undefined ? opts.scenario : state.scenario,
        session_file: opts.sessionFile !== undefined ? opts.sessionFile : state.sessionFile,
        tab: state.activeTab || 'story',
        include_gm_secrets: state.showSecrets,
        gm_reveal: Boolean(state.gmReveal),
        set_active: Boolean(opts.setActive),
      });
      if (payload) applyDashboard(payload, opts);
    } finally {
      state.pollInFlight = false;
    }
  }

  function applyDashboard(payload, opts = {}) {
    const nextKey = computeSnapshotKey(payload);
    if (state.awaitingNarrator) {
      const turns = payload?.active?.turns || [];
      const lastRole = String(turns[turns.length - 1]?.role || '').toLowerCase();
      const timedOut = Date.now() > state.awaitingUntil;
      const gotNarrator = nextKey !== state.awaitingBaselineKey && (lastRole === 'narrator' || lastRole === 'opening');
      if (gotNarrator || timedOut) {
        state.awaitingNarrator = false;
        state.awaitingBaselineKey = null;
        if (gotNarrator) {
          setTimeout(() => {
            if (!state.pollInFlight && !state.editingTurnIndex) {
              refreshDashboard({ silent: true, onlyIfChanged: true });
            }
          }, 2500);
        }
      }
    }
    if (opts.onlyIfChanged && nextKey === state.lastSnapshotKey) return;
    state.lastSnapshotKey = nextKey;
    state.data = payload;
    if (payload.chat_prefs && typeof payload.chat_prefs.auto_rename_chat === 'boolean') {
      state.autoRenameChat = payload.chat_prefs.auto_rename_chat;
    }
    state.swipeCache = {};
    if (payload.active) {
      state.scenario = payload.active.slug;
      state.sessionFile = payload.active.current_session;
    } else if (payload.scenarios?.length) {
      state.scenario = payload.scenarios[0].slug;
    } else {
      state.scenario = null;
      state.sessionFile = null;
    }
    renderAll();
  }

  function renderAll() {
    renderHeader();
    renderSceneBanner();
    renderStory();
    renderMap();
    renderLore();
    renderSheets();
    renderDirector();
    renderSettings();
    renderOracles();
    renderPhoneDrawer();
    if (state.drawerEntry && $('entryOverlay').classList.contains('open')) {
      renderEntryPortraitSection(state.drawerEntry);
      renderEntryRelationshipSection(state.drawerEntry);
    }
    if (state.lightbox) {
      refreshLightboxGallery();
    }
  }

  function getActiveFeatures(ov) {
    const arr = Array.isArray(ov?.features) ? ov.features : ['craft'];
    return new Set(arr);
  }

  function isCurrentChatBound() {
    if (!state.scenario) return false;
    if (state.pinnedToolScenario && state.pinnedToolScenario === state.scenario) return true;
    const cp = state.data?.chat_prefs;
    if (cp?.bound_scenario && cp.bound_scenario === state.scenario && !state.pinnedToolScenario) return true;
    return false;
  }

  function renderHeader() {
    const sel = $('scenarioSelect');
    const scenarios = state.data?.scenarios || [];
    sel.innerHTML = scenarios.length
      ? scenarios.map((s) => `<option value="${esc(s.slug)}" ${s.slug === state.scenario ? 'selected' : ''}>${esc(s.title)}</option>`).join('')
      : '<option value="">No scenarios</option>';
    const activeScenObj = scenarios.find((s) => s.slug === state.scenario);
    const activeTitle = activeScenObj?.title || state.scenario || 'story';
    const bindBtn = $('btnBindChat');
    if (bindBtn) {
      if (state.canSendMessage && state.scenario) {
        bindBtn.style.display = '';
        const bound = isCurrentChatBound();
        bindBtn.classList.toggle('active', bound);
        bindBtn.textContent = bound ? '📌' : '📌 Link';
        bindBtn.title = bound
          ? `This chat is assigned to "${activeTitle}". Click to re-sync or rename chat.`
          : `Assign this chat to "${activeTitle}" (auto-switches here & renames chat)`;
      } else {
        bindBtn.style.display = 'none';
      }
    }
    $('btnNewScenario').style.display = '';
    if ($('btnGuidedNewScen')) $('btnGuidedNewScen').style.display = state.canSendMessage ? '' : 'none';
    $('composerBox').style.display = state.canSendMessage ? 'flex' : 'none';
    $('globalNotice').style.display = state.canSendMessage ? 'none' : 'block';
    $('btnStartSession').style.display = '';

    const feats = getActiveFeatures(state.data?.active?.overview);
    const hasContinuity = feats.has('continuity');
    const hasRpg = feats.has('rpg');
    const hasCraft = feats.has('craft');
    const hasSheetsDrawer = hasRpg || hasContinuity;
    const hasOraclesDrawer = feats.has('oracles');
    const activeOv = state.data?.active?.overview || {};
    const hasMapTab = Boolean(
      state.data?.active
      && feats.has('lifesim')
      && activeOv.lifesim_config?.modules?.map !== false
      && state.data?.active?.sim?.map?.enabled !== false
    );
    const tabStoryBtn = $('tabStory');
    if (tabStoryBtn) {
      tabStoryBtn.style.display = hasMapTab ? '' : 'none';
      tabStoryBtn.classList.toggle('active', state.activeTab !== 'map');
    }
    const tabMapBtn = $('tabMap');
    if (tabMapBtn) {
      tabMapBtn.style.display = hasMapTab ? '' : 'none';
      tabMapBtn.classList.toggle('active', hasMapTab && state.activeTab === 'map');
    }
    if (!hasMapTab && state.activeTab === 'map') {
      setTab('story');
    }
    syncSceneMenuPopover();
    const phoneData = state.data?.active?.sim?.phone;
    const hasPhone = Boolean(phoneData && phoneData.enabled);
    const btnPhone = $('btnPhone');
    if (btnPhone) {
      btnPhone.style.display = hasPhone ? '' : 'none';
      btnPhone.classList.toggle('active', hasPhone && state.phoneOpen);
      const pBadge = $('phoneTriggerBadge');
      if (pBadge) {
        const over = Number(phoneData?.badges?.overdue_bills_count || 0);
        const due = Number(phoneData?.badges?.due_bills_count || 0);
        const unreadTexts = Number(phoneData?.badges?.unread_texts_count || 0);
        /* --- Life-Sim Phone Feed (#10) --- */
        const unreadFeed = Number(phoneData?.badges?.unread_feed_count ?? phoneData?.feed?.unread_count ?? 0);
        if (hasPhone && over > 0) {
          pBadge.textContent = String(over + unreadTexts);
          pBadge.className = 'phone-trigger-badge is-overdue';
          pBadge.style.display = '';
          const bits = [`${over} overdue bill${over === 1 ? '' : 's'}`];
          if (unreadTexts > 0) bits.push(`${unreadTexts} unread text${unreadTexts === 1 ? '' : 's'}`);
          btnPhone.title = `In-Game Phone (${bits.join(' · ')})`;
        } else if (hasPhone && unreadTexts > 0) {
          pBadge.textContent = String(unreadTexts);
          pBadge.className = 'phone-trigger-badge is-unread';
          pBadge.style.display = '';
          btnPhone.title = `In-Game Phone (${unreadTexts} unread text${unreadTexts === 1 ? '' : 's'})`;
        } else if (hasPhone && due > 0) {
          pBadge.textContent = String(due);
          pBadge.className = 'phone-trigger-badge is-due';
          pBadge.style.display = '';
          btnPhone.title = `In-Game Phone (${due} bill${due === 1 ? '' : 's'} due today)`;
        } else if (hasPhone && unreadFeed > 0) {
          pBadge.textContent = String(unreadFeed);
          pBadge.className = 'phone-trigger-badge is-feed';
          pBadge.style.display = '';
          btnPhone.title = `In-Game Phone (${unreadFeed} new feed post${unreadFeed === 1 ? '' : 's'})`;
        } else {
          pBadge.style.display = 'none';
          btnPhone.title = 'In-Game Phone (Contacts, Messages, Bank, Calendar & Feed)';
        }
      }
    }
    if (!hasPhone && state.phoneOpen) {
      setPhoneOpen(false);
    }
    $('navSheets').style.display = hasSheetsDrawer ? '' : 'none';
    if (hasContinuity && hasRpg) {
      $('navSheets').textContent = 'Sheets';
      $('navSheets').title = 'Progress Clocks, Calendar & Character Sheets';
      $('sheetsDrawerTitle').textContent = 'Clocks, Calendar & Sheets';
    } else if (hasContinuity) {
      $('navSheets').textContent = 'Clocks';
      $('navSheets').title = 'Progress Clocks & Upcoming Calendar';
      $('sheetsDrawerTitle').textContent = 'Clocks & Calendar';
    } else if (hasRpg) {
      $('navSheets').textContent = 'Sheets';
      $('navSheets').title = 'Character Sheets';
      $('sheetsDrawerTitle').textContent = 'Character Sheets';
    }
    const dirParts = ['Director'];
    if (hasCraft) dirParts.push('Craft');
    if (hasContinuity) dirParts.push('Memory');
    $('directorDrawerTitle').textContent = dirParts.length > 2 ? `${dirParts[0]}, ${dirParts[1]} & ${dirParts[2]}` : dirParts.join(' & ');
    $('navDirector').title = $('directorDrawerTitle').textContent;
    $('navOracles').style.display = hasOraclesDrawer ? '' : 'none';
    $('btnEndScene').style.display = (state.canSendMessage && hasContinuity) ? '' : 'none';
    $('cardClocks').style.display = hasContinuity ? '' : 'none';
    $('cardCalendar').style.display = hasContinuity ? '' : 'none';
    $('cardSheets').style.display = hasRpg ? '' : 'none';
    if ((state.openDrawer === 'sheets' && !hasSheetsDrawer) || (state.openDrawer === 'oracles' && !hasOraclesDrawer)) {
      setDrawer(null);
    }

    const anchors = state.data?.active?.overview?.state?.scene_anchor || [];
    const badge = $('badgeAnchor');
    if (anchors.length) {
      badge.textContent = String(anchors.length);
      badge.style.display = '';
    } else {
      badge.style.display = 'none';
    }
  }

  async function fetchBackdropUri(slug, file, mtime = 0, location = null) {
    if (!slug || !file) return null;
    const key = `${slug}::${file}::${mtime || 0}`;
    if (state.backdropCache[key]) return state.backdropCache[key];
    if (state.backdropInFlight[key]) return state.backdropInFlight[key];
    const activeBdFile = state.data?.active?.backdrop_info?.file;
    const args = (file && file !== activeBdFile)
      ? { scenario: slug, location, file }
      : { scenario: slug, location };
    const req = callTool('ui_get_backdrop', args).then((res) => {
      delete state.backdropInFlight[key];
      if (res?.available && res?.data_uri) {
        state.backdropCache[key] = res.data_uri;
        return res.data_uri;
      }
      return null;
    }).catch(() => {
      delete state.backdropInFlight[key];
      return null;
    });
    state.backdropInFlight[key] = req;
    return req;
  }

  async function fetchPortraitUri(slug, castSlug, mtime = 0) {
    if (!slug || !castSlug) return null;
    const norm = String(castSlug).toLowerCase();
    const key = `${slug}::${norm}::${mtime || 0}`;
    if (state.portraitCache[key]) return state.portraitCache[key];
    if (state.portraitInFlight[key]) return state.portraitInFlight[key];
    const req = callTool('ui_get_portrait', { scenario: slug, slug: norm }).then((res) => {
      delete state.portraitInFlight[key];
      if (res?.available && res?.data_uri) {
        state.portraitCache[key] = res.data_uri;
        return res.data_uri;
      }
      return null;
    }).catch(() => {
      delete state.portraitInFlight[key];
      return null;
    });
    state.portraitInFlight[key] = req;
    return req;
  }

  function hydratePortraitEl(containerEl, slug, castSlug, mtime, fallbackInitial, fallbackColor) {
    const norm = String(castSlug || '').toLowerCase();
    const key = `${slug}::${norm}::${mtime || 0}`;
    const cached = state.portraitCache[key];
    if (cached) {
      containerEl.innerHTML = `<img src="${cached}" alt="${esc(castSlug)}" />`;
      return;
    }
    if (fallbackColor) containerEl.style.background = fallbackColor;
    containerEl.textContent = fallbackInitial || '?';
    fetchPortraitUri(slug, norm, mtime).then((uri) => {
      if (uri && document.body.contains(containerEl) && state.scenario === slug) {
        containerEl.innerHTML = `<img src="${uri}" alt="${esc(castSlug)}" />`;
      }
    });
  }

  async function fetchTurnImageUri(slug, file, mtime) {
    if (!slug || !file) return null;
    const key = `${slug}::${file}::${mtime || 0}`;
    if (state.turnImageCache[key]) return state.turnImageCache[key];
    if (state.turnImageInFlight[key]) return state.turnImageInFlight[key];
    const req = callTool('ui_get_turn_image', { scenario: slug, file }).then((res) => {
      delete state.turnImageInFlight[key];
      if (res?.available && res?.data_uri) {
        state.turnImageCache[key] = res.data_uri;
        return res.data_uri;
      }
      return null;
    }).catch(() => {
      delete state.turnImageInFlight[key];
      return null;
    });
    state.turnImageInFlight[key] = req;
    return req;
  }

  function hydrateTurnImageEl(frameEl, slug, file, mtime, turnIdx) {
    const key = `${slug}::${file}::${mtime || 0}`;
    const applyUri = (uri) => {
      if (!uri || !document.body.contains(frameEl) || state.scenario !== slug) return;
      const img = frameEl.querySelector('.turn-cg-img');
      const load = frameEl.querySelector('.turn-cg-loading');
      if (img) {
        img.src = uri;
        img.style.display = 'block';
      }
      if (load) load.style.display = 'none';
    };
    const cached = state.turnImageCache[key];
    if (cached) {
      applyUri(cached);
      return;
    }
    fetchTurnImageUri(slug, file, mtime).then((uri) => {
      if (uri) {
        applyUri(uri);
      } else if (document.body.contains(frameEl)) {
        const load = frameEl.querySelector('.turn-cg-loading');
        if (load) load.textContent = `Could not load POV image for Turn #${turnIdx}.`;
      }
    });
  }

  function buildMediaGallery(active) {
    if (!active) return [];
    const items = [];
    const bd = active.backdrop_info || {};
    const allBd = Array.isArray(bd.all_backdrops) ? bd.all_backdrops : [];
    const curFile = bd.file || null;
    allBd.forEach((fname) => {
      const stem = fname.replace(/\.[^.]+$/, '');
      const isCur = curFile && fname === curFile;
      items.push({
        id: `backdrop:${fname}`,
        kind: 'backdrop',
        slug: active.slug,
        file: fname,
        mtime: isCur ? (bd.mtime || 0) : 0,
        location: isCur ? (bd.location || stem) : stem.replace(/-/g, ' '),
        suggestedSlug: stem,
        title: isCur ? (bd.location || stem) : stem.replace(/-/g, ' '),
        subtitle: `Location Backdrop · ${fname}`,
        chipLabel: `🖼 ${stem}`,
      });
    });

    const portraits = active.portraits_info || {};
    const castList = active.overview?.cast || [];
    const castBySlug = {};
    castList.forEach((c) => { castBySlug[String(c.slug || '').toLowerCase()] = c; });
    Object.entries(portraits).forEach(([cSlug, info]) => {
      const c = castBySlug[cSlug];
      const name = c?.name || cSlug;
      items.push({
        id: `portrait:${cSlug}`,
        kind: 'portrait',
        slug: active.slug,
        castSlug: cSlug,
        castName: name,
        file: info?.file || `${cSlug}.png`,
        mtime: info?.mtime || 0,
        title: name,
        subtitle: `Character Portrait · ${info?.file || `${cSlug}.png`}`,
        chipLabel: `👤 ${name}`,
      });
    });

    const turnImgs = active.turn_images || {};
    Object.entries(turnImgs)
      .sort((a, b) => Number(a[0]) - Number(b[0]))
      .forEach(([tIdx, info]) => {
        const fname = info?.file;
        if (!fname) return;
        items.push({
          id: `turnimg:${fname}`,
          kind: 'turn_image',
          slug: active.slug,
          turnIndex: Number(tIdx),
          file: fname,
          mtime: info?.mtime || 0,
          title: `Turn #${tIdx} · POV Scene`,
          subtitle: `Inline POV Image · ${fname}`,
          chipLabel: `📷 #${tIdx}`,
        });
      });
    return items;
  }

  function openLightbox(targetId) {
    const active = state.data?.active;
    if (!active) return;
    const items = buildMediaGallery(active);
    if (!items.length) return;
    let idx = items.findIndex((it) => it.id === targetId);
    if (idx < 0) idx = 0;
    state.lightbox = { items, index: idx };
    $('imageLightbox').classList.add('open');
    renderLightbox();
  }

  function refreshLightboxGallery() {
    const active = state.data?.active;
    if (!state.lightbox || !active) return;
    const curId = state.lightbox.items[state.lightbox.index]?.id;
    const items = buildMediaGallery(active);
    if (!items.length) { closeLightbox(); return; }
    let idx = items.findIndex((it) => it.id === curId);
    if (idx < 0) idx = Math.min(state.lightbox.index, items.length - 1);
    state.lightbox = { items, index: idx };
    renderLightbox();
  }

  function closeLightbox() {
    state.lightbox = null;
    $('imageLightbox').classList.remove('open');
  }

  function stepLightbox(delta) {
    if (!state.lightbox || state.lightbox.items.length <= 1) return;
    const len = state.lightbox.items.length;
    state.lightbox.index = (state.lightbox.index + delta + len) % len;
    renderLightbox();
  }

  async function renderLightbox() {
    const lb = state.lightbox;
    if (!lb || !lb.items.length) return;
    const item = lb.items[lb.index];
    const multi = lb.items.length > 1;
    $('lbTitle').textContent = item.title;
    $('lbSub').textContent = item.subtitle;
    $('lbCounter').textContent = multi ? `${lb.index + 1} / ${lb.items.length}` : '';
    $('lbPrev').style.display = multi ? '' : 'none';
    $('lbNext').style.display = multi ? '' : 'none';
    $('lbRegen').style.display = state.canSendMessage ? '' : 'none';

    const thumbs = $('lbThumbs');
    if (multi) {
      thumbs.style.display = 'flex';
      thumbs.innerHTML = lb.items.map((it, i) => `
        <button class="lb-pill ${i === lb.index ? 'active' : ''}" data-i="${i}">${esc(it.chipLabel)}</button>
      `).join('');
      thumbs.querySelectorAll('.lb-pill').forEach((b) => {
        b.addEventListener('click', () => {
          if (!state.lightbox) return;
          state.lightbox.index = Number(b.dataset.i);
          renderLightbox();
        });
      });
    } else {
      thumbs.style.display = 'none';
    }

    const imgEl = $('lbImg');
    const loadEl = $('lbLoading');
    imgEl.style.display = 'none';
    loadEl.style.display = '';
    loadEl.textContent = 'Loading image...';

    const uri = item.kind === 'backdrop'
      ? await fetchBackdropUri(item.slug, item.file, item.mtime, item.location)
      : item.kind === 'turn_image'
        ? await fetchTurnImageUri(item.slug, item.file, item.mtime)
        : await fetchPortraitUri(item.slug, item.castSlug, item.mtime);

    if (!state.lightbox || state.lightbox.items[state.lightbox.index]?.id !== item.id) return;
    if (uri) {
      imgEl.src = uri;
      imgEl.style.display = 'block';
      loadEl.style.display = 'none';
    } else {
      loadEl.textContent = 'Could not load image file.';
    }
  }

  async function ensureBackdropLoaded(slug, bdInfo) {
    const key = `${slug}::${bdInfo?.file || ''}::${bdInfo?.mtime || 0}`;
    const banner = $('sceneBanner');
    const imgEl = $('sceneBackdropImg');
    if (!bdInfo?.available || !bdInfo?.file) {
      banner.classList.remove('has-backdrop');
      imgEl.style.backgroundImage = '';
      state.loadedBackdropKey = null;
      return;
    }
    if (state.backdropCache[key]) {
      imgEl.style.backgroundImage = `url("${state.backdropCache[key]}")`;
      banner.classList.add('has-backdrop');
      banner.classList.toggle('backdrop-hidden', state.backdropHidden);
      return;
    }
    if (state.loadedBackdropKey === key) return;
    state.loadedBackdropKey = key;
    const uri = await fetchBackdropUri(slug, bdInfo.file, bdInfo.mtime, bdInfo.location);
    if (uri && state.scenario === slug) {
      imgEl.style.backgroundImage = `url("${uri}")`;
      banner.classList.add('has-backdrop');
      banner.classList.toggle('backdrop-hidden', state.backdropHidden);
    }
  }

  function formatExplicitClock(st) {
    const day = (st.day_of_week || '').trim();
    const tm = (st.time || '').trim();
    let dateLabel = '';
    if (st.date && /^\d{4}-\d{2}-\d{2}$/.test(String(st.date).trim())) {
      const [y, m, d] = String(st.date).trim().split('-').map(Number);
      const months = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
      const dayShort = day ? day.slice(0, 3) : '';
      dateLabel = `${dayShort ? dayShort + ', ' : ''}${months[(m - 1) % 12]} ${d}, ${y}`;
    } else {
      dateLabel = [day, st.date].filter(Boolean).join(' ');
    }
    return [dateLabel, tm].filter(Boolean).join(' · ') || 'No clock';
  }

  function renderSceneBanner() {
    const active = state.data?.active;
    const banner = $('sceneBanner');
    if (!active) {
      banner.style.display = 'none';
      $('worldEditor').classList.remove('open');
      return;
    }
    banner.style.display = 'block';
    const ov = active.overview || {};
    const st = ov.state || {};
    const bdInfo = active.backdrop_info || {};
    const feats = getActiveFeatures(ov);
    const hasMapTab = Boolean(
      feats.has('lifesim')
      && ov.lifesim_config?.modules?.map !== false
      && active.sim?.map?.enabled !== false
    );

    $('analogClock').innerHTML = renderAnalogClockSvg(st.time);
    const locEl = $('wsLoc');
    locEl.textContent = st.location || 'Unknown location';
    locEl.classList.toggle('clickable', hasMapTab || (feats.has('backdrops') && bdInfo.available));
    locEl.title = hasMapTab
      ? `${st.location || 'Location'} — click to open World Map`
      : (st.location || 'Current location');
    $('wsClock').textContent = formatExplicitClock(st);
    const weatherTxt = (st.weather || '').trim();
    $('wsWeather').textContent = weatherTxt;
    $('wsWeather').style.display = weatherTxt ? '' : 'none';
    if ($('wsWeatherSep')) $('wsWeatherSep').style.display = weatherTxt ? '' : 'none';
    $('wsChaos').textContent = String(st.chaos_factor ?? 5);

    const sessSel = $('sessionSelect');
    const sessions = active.sessions || [];
    sessSel.innerHTML = sessions.length
      ? sessions.map((f) => `<option value="${esc(f)}" ${f === active.current_session ? 'selected' : ''}>${esc(f)}</option>`).join('')
      : '<option value="">No sessions</option>';

    const ocfg = ov.oracle_config || {};
    $('chaosCtl').style.display = (feats.has('oracles') && ocfg.use_chaos_factor) ? 'inline-flex' : 'none';
    $('btnExpandBackdrop').style.display = (feats.has('backdrops') && bdInfo.available) ? 'flex' : 'none';
    $('btnToggleBackdrop').style.display = (feats.has('backdrops') && bdInfo.available) ? 'flex' : 'none';
    $('btnToggleBackdrop').textContent = state.backdropHidden ? '🖼 Show Backdrop' : '🖼 Hide Backdrop';
    $('btnToggleBackdrop').title = state.backdropHidden ? 'Show scene backdrop' : 'Hide scene backdrop';
    $('btnGenBackdrop').style.display = (feats.has('backdrops') && state.canSendMessage) ? 'flex' : 'none';
    banner.classList.toggle('backdrop-hidden', state.backdropHidden || !feats.has('backdrops'));
    if (feats.has('backdrops')) ensureBackdropLoaded(active.slug, bdInfo);
    else { banner.classList.remove('has-backdrop'); $('sceneBackdropImg').style.backgroundImage = ''; }

    const castReg = buildCastRegistry(ov.cast || []);
    const portraits = active.portraits_info || {};
    const schedActive = Boolean(feats.has('lifesim') && ov.lifesim_config?.modules?.schedules !== false);
    const hereNowList = Array.isArray(active.sim?.presence?.here_now) ? active.sim.presence.here_now : [];

    // Non-Life-Sim (or schedules-off) Present Cast compact chip + solid popover
    const presentStrip = $('presentStrip');
    const presentSlugs = Array.isArray(st.present_cast) ? st.present_cast : [];
    if (presentStrip) {
      if (!schedActive && presentSlugs.length > 0) {
        const firstEntry = castReg.bySlug[String(presentSlugs[0] || '').toLowerCase()] || castReg.bySlug[presentSlugs[0]];
        const firstName = String(firstEntry?.name || presentSlugs[0] || '').split(/\s+/)[0];
        const extra = presentSlugs.length > 1 ? ` +${presentSlugs.length - 1}` : '';
        const isOpen = state.openHudPopover === 'present';
        const rowsHtml = presentSlugs.map((rawSlug) => {
          const norm = String(rawSlug || '').toLowerCase();
          const entry = castReg.bySlug[norm] || castReg.bySlug[rawSlug];
          const name = entry?.name || rawSlug;
          const color = entry?.color || '#7cc4fa';
          const initial = String(name).trim().charAt(0).toUpperCase() || '?';
          const hasP = Boolean(portraits[norm]);
          return `
            <button type="button" class="pop-npc-row present-row-btn" data-slug="${esc(norm)}" data-rel="${esc(entry?.rel_path || `cast/${norm}.md`)}" data-has-portrait="${hasP ? '1' : '0'}">
              <span class="present-avatar" data-avatar-slug="${esc(norm)}" style="background:${color};">${esc(initial)}</span>
              <span class="pop-npc-info">
                <span class="pop-npc-name">${esc(name)}</span>
                <span class="pop-npc-sub">${entry?.mood ? `Mood: ${esc(entry.mood)}` : 'Open character card'}</span>
              </span>
            </button>`;
        }).join('');
        presentStrip.style.display = 'inline-flex';
        presentStrip.innerHTML = `
          <button type="button" class="hud-status-chip ${isOpen ? 'open' : ''}" data-hud-pop="present" title="Present cast in scene">👥 ${esc(firstName)}${esc(extra)}</button>
          ${isOpen ? `<div class="solid-popover"><div class="popover-head"><span>Present in Scene</span><span>${presentSlugs.length}</span></div><div class="pop-npc-list">${rowsHtml}</div></div>` : ''}`;
        presentStrip.onclick = (e) => e.stopPropagation();
        presentStrip.querySelector('[data-hud-pop="present"]')?.addEventListener('click', (e) => {
          e.stopPropagation();
          setHudPopover('present');
        });
        presentStrip.querySelectorAll('.present-row-btn').forEach((btn) => {
          const cSlug = btn.dataset.slug;
          const pInfo = portraits[cSlug];
          if (pInfo) {
            const av = btn.querySelector('.present-avatar');
            const entry = castReg.bySlug[cSlug];
            const init = String(entry?.name || cSlug).trim().charAt(0).toUpperCase() || '?';
            hydratePortraitEl(av, active.slug, cSlug, pInfo.mtime || 0, init, entry?.color || '#7cc4fa');
          }
          btn.addEventListener('click', (e) => {
            e.stopPropagation();
            closeHudPopovers();
            if (btn.dataset.rel) {
              setDrawer('lore');
              openEntryOverlay(btn.dataset.rel);
            }
          });
        });
      } else {
        presentStrip.style.display = 'none';
        presentStrip.innerHTML = '';
      }
    }

    // Opt-in Life-Sim "Here Now" Compact Chip + Opaque Solid Popover
    const hereNowStrip = $('hereNowStrip');
    const showHereNow = Boolean(
      feats.has('lifesim')
      && ov.lifesim_config?.modules?.schedules !== false
      && hereNowList.length > 0
    );
    if (hereNowStrip) {
      if (showHereNow) {
        const firstNpc = hereNowList[0];
        const firstNorm = String(firstNpc.slug || '').toLowerCase();
        const firstName = String(firstNpc.name || castReg.bySlug[firstNorm]?.name || firstNpc.slug || '').split(/\s+/)[0];
        const extra = hereNowList.length > 1 ? ` +${hereNowList.length - 1}` : '';
        const isOpen = state.openHudPopover === 'hereNow';
        const rowsHtml = hereNowList.map((npc) => {
          const norm = String(npc.slug || '').toLowerCase();
          const entry = castReg.bySlug[norm] || castReg.bySlug[npc.slug];
          const name = npc.name || entry?.name || npc.slug;
          const color = entry?.color || '#7cc4fa';
          const initial = String(name).trim().charAt(0).toUpperCase() || '?';
          const relPath = npc.rel_path || entry?.rel_path || `cast/${norm}.md`;
          const subParts = [];
          if (npc.room && !npc.same_room) subParts.push(`In ${npc.room}`);
          else if (npc.room) subParts.push(npc.room);
          if (npc.activity) subParts.push(npc.activity);
          const subText = subParts.join(' · ') || 'Present here';
          return `
            <button type="button" class="pop-npc-row here-now-pill ${npc.same_room === false ? 'other-room' : ''}" data-slug="${esc(norm)}" data-rel="${esc(relPath)}" title="Open ${esc(name)}'s character card">
              <span class="here-now-avatar" data-avatar-slug="${esc(norm)}" style="background:${color};">${esc(initial)}</span>
              <span class="pop-npc-info">
                <span class="pop-npc-name">${esc(name)}</span>
                <span class="pop-npc-sub">${esc(subText)}</span>
              </span>
            </button>`;
        }).join('');
        hereNowStrip.style.display = 'inline-flex';
        hereNowStrip.innerHTML = `
          <button type="button" class="hud-status-chip ${isOpen ? 'open' : ''}" data-hud-pop="hereNow" title="NPCs physically here right now">👥 ${esc(firstName)}${esc(extra)}</button>
          ${isOpen ? `<div class="solid-popover"><div class="popover-head"><span>Here Now</span><span>${hereNowList.length}</span></div><div class="pop-npc-list">${rowsHtml}</div></div>` : ''}`;
        hereNowStrip.onclick = (e) => e.stopPropagation();
        hereNowStrip.querySelector('[data-hud-pop="hereNow"]')?.addEventListener('click', (e) => {
          e.stopPropagation();
          setHudPopover('hereNow');
        });
        hereNowStrip.querySelectorAll('.here-now-pill').forEach((btn) => {
          const cSlug = btn.dataset.slug;
          const pInfo = portraits[cSlug];
          if (pInfo) {
            const av = btn.querySelector('.here-now-avatar');
            const entry = castReg.bySlug[cSlug];
            const init = String(entry?.name || cSlug).trim().charAt(0).toUpperCase() || '?';
            hydratePortraitEl(av, active.slug, cSlug, pInfo.mtime || 0, init, entry?.color || '#7cc4fa');
          }
          btn.addEventListener('click', (e) => {
            e.stopPropagation();
            closeHudPopovers();
            if (btn.dataset.rel) {
              setDrawer('lore');
              openEntryOverlay(btn.dataset.rel);
            }
          });
        });
      } else {
        hereNowStrip.style.display = 'none';
        hereNowStrip.innerHTML = '';
      }
    }

    // Opt-in Life-Sim Needs Compact Chip + Opaque Solid Popover
    const needsStrip = $('needsStrip');
    const showNeeds = Boolean(
      feats.has('lifesim')
      && ov.lifesim_config?.modules?.needs !== false
      && active.needs
      && active.needs.enabled !== false
      && Array.isArray(active.needs.tracks)
      && active.needs.tracks.length > 0
    );
    if (needsStrip) {
      if (showNeeds) {
        const trackIcons = { energy: '⚡', mood: '☺', hunger: '🍴' };
        const tracks = active.needs.tracks;
        const hasCrit = tracks.some((t) => t.status === 'critical');
        const hasLow = tracks.some((t) => t.status === 'low');
        const chipTone = hasCrit ? 'tone-danger' : (hasLow ? 'tone-warn' : '');
        const chipSummary = tracks.slice(0, 3).map((t) => {
          const val = Math.max(0, Math.min(100, Math.round(Number(t.value ?? 0))));
          const icon = trackIcons[t.id] || '•';
          return `${icon}${val}`;
        }).join(' ');
        const isOpen = state.openHudPopover === 'needs';

        const tracksHtml = tracks.map((t) => {
          const val = Math.max(0, Math.min(100, Number(t.value ?? 0)));
          const stCls = t.status === 'critical' ? 'status-critical' : (t.status === 'low' ? 'status-low' : 'status-ok');
          const icon = trackIcons[t.id] || '•';
          const statusTxt = t.status && t.status !== 'ok' ? ` · ${t.status}` : '';
          return `
            <div class="need-pop-row ${stCls}" data-need-id="${esc(t.id)}">
              <div class="need-pop-head">
                <span>${icon} ${esc(t.label)}</span>
                <span>${val}/100${esc(statusTxt)}</span>
              </div>
              <div class="need-pop-bar"><div class="need-pop-fill" style="width:${val}%;"></div></div>
            </div>`;
        }).join('');

        const quickIds = ['eat', 'nap', 'sleep', 'relax'];
        const availById = {};
        (active.needs.recovery_actions || []).forEach((a) => { if (a?.id) availById[a.id] = a; });
        const quickButtons = quickIds
          .filter((id) => !active.needs.recovery_actions?.length || availById[id])
          .map((id) => {
            const act = availById[id] || { id, label: id.charAt(0).toUpperCase() + id.slice(1), minutes: 0 };
            const minLabel = act.minutes ? ` (+${act.minutes}m)` : '';
            return `<button type="button" class="need-act-btn" data-recovery-action="${esc(id)}" title="${esc(act.label)}${esc(minLabel)}">${esc(act.label)}${act.minutes ? ` <span style="opacity:0.7;font-size:10px;">+${act.minutes}m</span>` : ''}</button>`;
          }).join('');

        needsStrip.style.display = 'inline-flex';
        needsStrip.innerHTML = `
          <button type="button" class="hud-status-chip ${chipTone} ${isOpen ? 'open' : ''}" data-hud-pop="needs" title="Needs &amp; quick recovery actions">${esc(chipSummary)}</button>
          ${isOpen ? `
            <div class="solid-popover">
              <div class="popover-head"><span>Needs</span><span>Quick Recovery</span></div>
              <div class="needs-pop-tracks">${tracksHtml}</div>
              <div class="needs-actions">${quickButtons}</div>
            </div>` : ''}`;
        needsStrip.onclick = (e) => e.stopPropagation();
        needsStrip.querySelector('[data-hud-pop="needs"]')?.addEventListener('click', (e) => {
          e.stopPropagation();
          setHudPopover('needs');
        });
        needsStrip.querySelectorAll('.need-act-btn').forEach((btn) => {
          btn.addEventListener('click', async (e) => {
            e.stopPropagation();
            if (!state.scenario || btn.disabled) return;
            const actId = btn.dataset.recoveryAction;
            btn.disabled = true;
            try {
              const res = await callTool('ui_perform_recovery_action', { scenario: state.scenario, action: actId });
              if (res?.ok && state.data?.active) {
                if (res.needs) state.data.active.needs = res.needs;
                if (res.state && state.data.active.overview) state.data.active.overview.state = res.state;
                state.lastSnapshotKey = computeSnapshotKey(state.data);
                renderSceneBanner();
                const minTxt = res.minutes_elapsed ? ` · +${res.minutes_elapsed}m` : '';
                const tmTxt = res.clock?.time ? ` (${res.clock.time})` : '';
                showToast(`${res.action_label || actId}${minTxt}${tmTxt}`);
              }
            } finally {
              btn.disabled = false;
            }
          });
        });
      } else {
        needsStrip.style.display = 'none';
        needsStrip.innerHTML = '';
      }
    }

    // Opt-in Life-Sim Economy Compact Chip + Opaque Solid Popover
    const economyStrip = $('economyStrip');
    const showEconomy = Boolean(
      feats.has('lifesim')
      && ov.lifesim_config?.modules?.economy !== false
      && active.economy
      && active.economy.enabled !== false
    );
    if (economyStrip) {
      if (showEconomy) {
        const econ = active.economy;
        const curSym = econ.currency || '$';
        const fmtMoney = (amt) => {
          const n = Number(amt ?? 0);
          const sign = n < 0 ? '-' : '';
          const a = Math.abs(n);
          return `${sign}${curSym}${Number.isInteger(a) ? a : a.toFixed(2)}`;
        };
        const cashLabel = econ.cash_formatted || fmtMoney(econ.cash);
        const nb = econ.next_bill;
        const overdueCount = (econ.overdue_bills || []).length;
        const hasOverdue = overdueCount > 0 || nb?.status === 'overdue';
        const hasDue = nb?.status === 'due';
        const chipTone = hasOverdue ? 'tone-danger' : (hasDue ? 'tone-warn' : '');
        const dotHtml = hasOverdue
          ? '<span class="chip-status-dot danger" title="Overdue bill"></span>'
          : (hasDue ? '<span class="chip-status-dot warn" title="Bill due today"></span>' : '');
        const isOpen = state.openHudPopover === 'economy';

        let billHtml = '';
        if (nb) {
          const nbSt = nb.status === 'overdue' ? 'status-overdue' : (nb.status === 'due' ? 'status-due' : 'status-upcoming');
          const nbAmt = nb.amount_formatted || fmtMoney(nb.amount);
          const icon = nb.status === 'overdue' ? '⚠' : '📅';
          const dueTag = nb.status === 'overdue'
            ? `overdue ${nb.due_date}`
            : (nb.status === 'due' ? 'due today' : `due ${nb.due_date}`);
          const extraOverdue = overdueCount > 1 ? ` (+${overdueCount - 1} more)` : '';
          billHtml = `
            <div class="econ-pop-bill ${nbSt}" data-econ-bill="${esc(nb.id)}">
              <div style="display:flex;flex-direction:column;gap:1px;min-width:0;">
                <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${icon} ${esc(nb.name)} · ${esc(nbAmt)}</strong>
                <span style="font-size:10.5px;color:var(--solid-muted);">${esc(dueTag)}${esc(extraOverdue)}</span>
              </div>
              <button type="button" class="econ-btn econ-pay-btn" data-pay-bill="${esc(nb.id)}" title="Pay ${esc(nb.name)} (${esc(nbAmt)})">Pay</button>
            </div>`;
        }

        const jobs = Array.isArray(econ.jobs) ? econ.jobs : [];
        let shiftHtml = '';
        if (jobs.length > 0) {
          const validIds = jobs.map((j) => j.id);
          if (!state.selectedJobId || !validIds.includes(state.selectedJobId)) {
            state.selectedJobId = jobs[0].id;
          }
          const optsHtml = jobs.map((j) => {
            const hrs = Math.round((Number(j.minutes || 240) / 60) * 10) / 10;
            const sel = j.id === state.selectedJobId ? ' selected' : '';
            return `<option value="${esc(j.id)}"${sel}>${esc(j.title)} (+${esc(fmtMoney(j.pay))} · ${hrs}h)</option>`;
          }).join('');
          shiftHtml = `
            <div class="econ-shift-wrap">
              <span style="font-size:10.5px;font-weight:600;color:var(--solid-muted);">Work Shift</span>
              <select class="econ-job-select" aria-label="Work shift job">${optsHtml}</select>
              <div class="econ-shift-btns">
                <button type="button" class="econ-btn econ-shift-btn" data-shift-mode="fast_skip" title="Fast-Skip shift (0 tokens: advance clock, earn pay, tick needs)">⏩ Fast-Skip</button>
                <button type="button" class="econ-btn econ-shift-btn" data-shift-mode="play" title="Play Shift live (travel to job venue and start interactive scene)">▶ Play Shift</button>
              </div>
            </div>`;
        }

        economyStrip.style.display = 'inline-flex';
        economyStrip.innerHTML = `
          <button type="button" class="hud-status-chip ${chipTone} ${isOpen ? 'open' : ''}" data-hud-pop="economy" data-econ-cash title="Cash, bills &amp; work shifts">${esc(cashLabel)}${dotHtml}</button>
          ${isOpen ? `
            <div class="solid-popover">
              <div class="popover-head"><span>Finances &amp; Work</span><span>${esc(cashLabel)}</span></div>
              <div class="econ-pop-balance"><span style="color:var(--solid-muted);">Cash Balance</span><strong>${esc(cashLabel)}</strong></div>
              ${billHtml || '<div style="font-size:11px;color:var(--solid-muted);">No upcoming bills.</div>'}
              ${shiftHtml}
            </div>` : ''}`;
        economyStrip.onclick = (e) => e.stopPropagation();
        economyStrip.querySelector('[data-hud-pop="economy"]')?.addEventListener('click', (e) => {
          e.stopPropagation();
          setHudPopover('economy');
        });

        const payBtn = economyStrip.querySelector('.econ-pay-btn');
        if (payBtn) {
          payBtn.addEventListener('click', async (e) => {
            e.stopPropagation();
            if (!state.scenario || payBtn.disabled) return;
            const bid = payBtn.dataset.payBill;
            payBtn.disabled = true;
            try {
              const res = await callTool('ui_pay_bill', { scenario: state.scenario, bill_id: bid });
              if (res?.ok && state.data?.active) {
                if (res.economy) state.data.active.economy = res.economy;
                if (res.state && state.data.active.overview) state.data.active.overview.state = res.state;
                if (res.phone && state.data.active.sim) state.data.active.sim.phone = res.phone;
                state.lastSnapshotKey = computeSnapshotKey(state.data);
                renderHeader();
                renderSceneBanner();
                renderSheets();
                renderPhoneDrawer();
                showToast(`Paid ${res.bill?.name || bid} (${res.cash_formatted || fmtMoney(res.cash)} left)`);
              }
            } finally {
              payBtn.disabled = false;
            }
          });
        }

        const jobSel = economyStrip.querySelector('.econ-job-select');
        if (jobSel) {
          jobSel.addEventListener('change', (e) => {
            e.stopPropagation();
            state.selectedJobId = jobSel.value;
          });
        }

        economyStrip.querySelectorAll('.econ-shift-btn').forEach((btn) => {
          btn.addEventListener('click', async (e) => {
            e.stopPropagation();
            if (!state.scenario || btn.disabled) return;
            const jid = jobSel ? jobSel.value : (jobs[0]?.id || '');
            if (!jid) return;
            const mode = btn.dataset.shiftMode || 'fast_skip';
            btn.disabled = true;
            try {
              const res = await callTool('ui_work_shift', {
                scenario: state.scenario,
                job_id: jid,
                mode,
                friction_roll: false,
              });
              if (res?.ok && state.data?.active) {
                if (res.economy) state.data.active.economy = res.economy;
                if (res.needs) state.data.active.needs = res.needs;
                if (res.state && state.data.active.overview) state.data.active.overview.state = res.state;
                if (res.phone && state.data.active.sim) state.data.active.sim.phone = res.phone;
                state.lastSnapshotKey = computeSnapshotKey(state.data);
                renderHeader();
                renderSceneBanner();
                renderSheets();
                renderPhoneDrawer();
                if (mode === 'play' && res.dispatch_prompt) {
                  closeHudPopovers();
                  markAwaitingNarrator();
                  await sendChat(res.dispatch_prompt);
                  showToast(`Started shift: ${res.job?.title || jid}`);
                } else {
                  const tm = res.clock?.time ? ` · ${res.clock.time}` : '';
                  showToast(`Shift done: +${fmtMoney(res.pay)}${tm}`);
                }
              }
            } finally {
              btn.disabled = false;
            }
          });
        });
      } else {
        economyStrip.style.display = 'none';
        economyStrip.innerHTML = '';
      }
    }

    if (!$('worldEditor').classList.contains('open')) {
      $('weDate').value = st.date || '';
      $('weDay').value = st.day_of_week || '';
      $('weTime').value = st.time || '';
      $('weWeather').value = st.weather || '';
      $('weLocation').value = st.location || '';
    }
  }

