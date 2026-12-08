import React from 'react';
import {AbsoluteFill, Audio, OffthreadVideo, Sequence, staticFile, useCurrentFrame, useVideoConfig, spring, interpolate, delayRender, continueRender} from 'remotion';

// RIYIO reference style — see docs/REFERENCE_STYLE.md
// Captions: speaker-side styles adapted from pro-edit (caption_patterns.py P01-P15 + vicestyle.py). R00 glow is retired (never picked).

type CapWord = {t: string; c: string; size: number; s: number; e?: number; small?: boolean};
type CapLine = {h: number; sp: number; words: CapWord[]};
type CapEvent = {start: number; end: number; x: number; y: number; w: number; h: number; pad: number;
  align: 'left' | 'right' | 'center'; zone: string; punch: boolean; ls?: number; lines: CapLine[]};
type Rect = {x: number; y: number; w: number; h: number};
// RIYIO story edit (BiBi's ref1, Dec 4): 2-3 separate conversations of the lead, back to back from frame 0.
// Inserts = short muted cutaways (the thing they talk about / the listener's reaction) over the conversation,
// whose own audio keeps playing. Caption times are relative to the scene start.
type Insert = {src: string; at: number; frames: number; kind?: string};
type Scene = {src: string; from: number; frames: number; captions: CapEvent[]; inserts?: Insert[]};
// white hook banner height (10% of the 1350px frame)
const BANNER_H = 135;

export type JuraijProps = {
  hook: string;            // white top banner title (whole video). No opening question caption (removed Nov 24).
  // pro-edit timeline: intro montage -> dialogue (music ducked) -> drop on the punch word -> montage
  introClips?: string[];   // opening beat-cut montage, music at full level
  introFrames?: number[];
  scenes?: Scene[];         // story edit: conversation 1 at frame 0, then 2 (and 3); replaces dialogueSrc
  sceneFlashFrames?: number[]; // white flash (+ whoosh, in whooshFrames) on the first scene change; later = hard cut
  dialogueSrc: string;
  dialogueFrom?: number;   // frame where the dialogue starts (= sum of introFrames)
  dialogueFrames: number;  // dialogue ends when the punch word ends (character goes quiet)
  dropFrame: number;       // absolute frame of the punch word start = beat drop
  actionClips: string[];   // post-drop montage
  actionFrames: number[];
  actionKinds?: string[];  // flurry | beat
  musicSrc?: string;       // one song for the whole video (drop beat on dropFrame)
  captions: CapEvent[];
  captionFont: string;     // key of FONT (15 OFL typography styles, see pipeline_lib/captions.py TYPO)
  captionLook: string;     // letter treatment, see lookStyle()
  bedSrc: string;
  bedVolume: number;
  dropSrc: string;
  hitSrc: string;
  whooshSrc: string;
  hitFrames?: number[];    // hit SFX on the strongest cuts (drop + hero shots)
  whooshFrames?: number[]; // whoosh just before each hero cut
  picture: Rect;           // movie picture inside the 4:5 frame
  wmSize: number;
  wmOpacity?: number;      // glass-like RIYIO mark (~0.3)
  durationInFrames: number;
};

// Bundled OFL fonts (remotion/public/fonts) so the runner always has them.
const FONT_FACES: [string, string, FontFaceDescriptors][] = [
  ['RiyioAnton', 'fonts/Anton-Regular.ttf', {weight: '400'}],
  ['RiyioPlayfair', 'fonts/PlayfairDisplay.ttf', {weight: '400 900'}],
  ['RiyioPlayfair', 'fonts/PlayfairDisplay-Italic.ttf', {weight: '400 900', style: 'italic'}],
  ['RiyioArchivo', 'fonts/ArchivoBlack-Regular.ttf', {weight: '400'}],
  ['RiyioBebas', 'fonts/BebasNeue-Regular.ttf', {weight: '400'}],
  ['RiyioFredoka', 'fonts/Fredoka-VF.ttf', {weight: '300 700'}],
  ['RiyioCaveat', 'fonts/CaveatBrush-Regular.ttf', {weight: '400'}],
  ['RiyioCourier', 'fonts/CourierPrime-Bold.ttf', {weight: '400'}],
  ['RiyioMontserrat', 'fonts/Montserrat-VF.ttf', {weight: '100 900'}],
  ['RiyioPoppins', 'fonts/Poppins-Black.ttf', {weight: '400'}],
  ['RiyioBarlow', 'fonts/BarlowCondensed-BlackItalic.ttf', {weight: '400'}],
  ['RiyioRaleway', 'fonts/Raleway-VF.ttf', {weight: '100 900'}],
  ['RiyioOswald', 'fonts/Oswald-VF.ttf', {weight: '200 700'}],
  ['RiyioRubik', 'fonts/Rubik-VF.ttf', {weight: '300 900'}],
  ['RiyioRubikDirt', 'fonts/RubikDirt-Regular.ttf', {weight: '400'}],
  ['RiyioBangers', 'fonts/Bangers-Regular.ttf', {weight: '400'}],
  ['RiyioTiltNeon', 'fonts/TiltNeon-VF.ttf', {weight: '400'}],
  ['RiyioInter', 'fonts/Inter-VF.ttf', {weight: '100 900'}],
  // BiBi Dec 8 approved caption set
  ['RiyioQuantico', 'fonts/Quantico-BoldItalic.ttf', {weight: '400', style: 'italic'}],
  ['RiyioChakra', 'fonts/ChakraPetch-BoldItalic.ttf', {weight: '400', style: 'italic'}],
  ['RiyioPoppinsI', 'fonts/Poppins-SemiBoldItalic.ttf', {weight: '400', style: 'italic'}],
  ['RiyioPlayfairI', 'fonts/PlayfairDisplay-Italic-VF.ttf', {weight: '400 900', style: 'italic'}],
];
if (typeof document !== 'undefined') {
  const handle = delayRender('riyio-fonts');
  Promise.all(FONT_FACES.map(([fam, file, desc]) => new FontFace(fam, `url('${staticFile(file)}')`, desc).load()))
    .then((faces) => { faces.forEach((f) => (document.fonts as unknown as {add: (x: FontFace) => void}).add(f)); continueRender(handle); })
    .catch((e) => { console.error('font load failed', e); continueRender(handle); });
}
const FONT: Record<string, string> = {anton: '"RiyioAnton", "Anton", Impact, sans-serif', playfair: '"RiyioPlayfair", "Playfair Display", "P052", serif',
  archivo: '"RiyioArchivo", sans-serif', bebas: '"RiyioBebas", sans-serif', fredoka: '"RiyioFredoka", sans-serif',
  caveat: '"RiyioCaveat", cursive', courier: '"RiyioCourier", monospace', montserrat: '"RiyioMontserrat", sans-serif',
  poppins: '"RiyioPoppins", sans-serif', barlow: '"RiyioBarlow", sans-serif', raleway: '"RiyioRaleway", sans-serif',
  oswald: '"RiyioOswald", sans-serif', rubik: '"RiyioRubik", sans-serif', rubikdirt: '"RiyioRubikDirt", sans-serif',
  bangers: '"RiyioBangers", cursive', tiltneon: '"RiyioTiltNeon", sans-serif', inter: '"RiyioInter", sans-serif',
  quantico: '"RiyioQuantico", sans-serif', chakra: '"RiyioChakra", sans-serif', poppinsi: '"RiyioPoppinsI", sans-serif',
  playfairi: '"RiyioPlayfairI", serif'};
const ITALIC_FONTS = new Set(['quantico', 'chakra', 'poppinsi', 'playfairi']);
// Dec 8 approved look: sharp letters, thin black outline + hard offset shadow, no glow / blur / haze
const REF_OUTLINE = '0 0 1px #000, 1px 1px 0 #000, -1px -1px 0 #000, 1px -1px 0 #000, -1px 1px 0 #000, 2px 3px 0 rgba(0,0,0,0.9), 3px 4px 2px rgba(0,0,0,0.6)';
// CSS weight per font (must match FONT_AXES in pipeline_lib/captions.py, which measures the same text)
const WEIGHT: Record<string, number> = {fredoka: 700, montserrat: 800, raleway: 300, oswald: 700, rubik: 800, inter: 600};

// The 15 letter treatments (BiBi Dec 4: real different styles, not colour swaps). Per word: c = palette colour,
// active = the word being said now, spoken = already said.
const lookStyle = (look: string, w: CapWord, active: boolean, spoken: boolean, wi: number): React.CSSProperties => {
  const z = w.size;
  const c = w.small ? '#FFFFFF' : w.c;
  switch (look) {
    case 'ref':          // BiBi Dec 8: key words coloured, fillers white, crisp outline, no glow
      return {color: c, textShadow: REF_OUTLINE, WebkitTextStroke: `${Math.max(1, Math.round(z / 40))}px #000`, paintOrder: 'stroke fill'};
    case 'outline':      // heavy wide sans, thick hard black outline, no shadow
      return {color: c, WebkitTextStroke: `${Math.round(z / 8)}px #000`, paintOrder: 'stroke fill'};
    case 'condensed':    // tall condensed caps, tracked out, soft cinematic shadow, no outline
      return {color: w.small ? '#EDEDED' : c, textShadow: '0 4px 14px rgba(0,0,0,0.9), 0 0 2px rgba(0,0,0,0.9)'};
    case 'rounded':      // soft rounded lowercase, white letters in a fat coloured outline
      return {color: '#FFFFFF', WebkitTextStroke: `${Math.round(z / 6)}px ${w.small ? '#EC4899' : w.c}`, paintOrder: 'stroke fill',
        textShadow: '0 5px 0 rgba(0,0,0,0.55)'};
    case 'hand':         // marker handwriting, slight tilt per word
      return {color: c, transform: `rotate(${wi % 2 ? 3 : -4}deg)`, display: 'inline-block', textShadow: '2px 3px 0 rgba(0,0,0,0.85)'};
    case 'typewriter':   // monospace cream letters typed one by one
      return {color: '#F5ECD7', textShadow: '0 2px 6px rgba(0,0,0,0.95), 0 0 1px #000'};
    case 'pill':         // every word on its own rounded pill, key words on a coloured pill
      return {color: w.small ? '#111' : '#FFF', background: w.small ? '#FFFFFF' : w.c, borderRadius: z, padding: `${Math.round(z * 0.12)}px ${Math.round(z * 0.28)}px`,
        boxShadow: '0 4px 12px rgba(0,0,0,0.5)'};
    case 'karaoke':      // whole line visible, the spoken word lights up and grows, the rest stay dim
      return {color: active ? c : spoken ? '#FFFFFF' : 'rgba(255,255,255,0.38)', WebkitTextStroke: `${Math.round(z / 14)}px #000`,
        paintOrder: 'stroke fill', transform: active ? 'scale(1.12)' : 'none', display: 'inline-block',
        margin: active ? `0 ${Math.round(z * 0.07)}px` : 0};
    case 'italic':       // condensed black italic with a long double drop shadow
      return {color: c, textShadow: '4px 4px 0 #000, 10px 10px 0 rgba(220,38,38,0.9)'};
    case 'thin':         // light-weight wide-tracked lowercase
      return {color: c, textShadow: '0 2px 10px rgba(0,0,0,0.95)'};
    case 'stack':        // tiny stacked words + one giant key word
      return w.small ? {color: '#FFFFFF', fontWeight: 400, textShadow: '0 2px 6px rgba(0,0,0,0.95)'}
        : {color: c, textShadow: '0 6px 0 rgba(0,0,0,0.85)', letterSpacing: '-0.01em'};
    case 'marker':       // highlighter band behind key words
      return w.small ? {color: '#FFFFFF', textShadow: '0 3px 8px rgba(0,0,0,0.95)'}
        : {color: '#111', background: `linear-gradient(180deg, transparent 32%, ${w.c} 32%, ${w.c} 92%, transparent 92%)`, padding: `0 ${Math.round(z * 0.1)}px`};
    case 'stamp':        // rough ink stamp letters (block gets a rough frame + tilt)
      return {color: '#EF4444', textShadow: '0 0 1px rgba(0,0,0,0.6)'};
    case 'comic':        // comic caps, black outline, hard offset shadow, bouncing tilt
      return {color: w.small ? '#111111' : c, transform: `rotate(${wi % 2 ? 4 : -4}deg)`, display: 'inline-block'};
    case 'neon':         // neon tube sans: white core, coloured glow
      {const g = w.small ? '#EC4899' : c;
       return {color: '#FFFFFF', textShadow: `0 0 4px #fff, 0 0 10px ${g}, 0 0 22px ${g}, 0 0 44px ${g}`};}
    case 'bar':          // plain subtitle text, dark bar behind the whole block
      return {color: c};
    default:             // old Anton + hard shadow (only for old plans)
      return {color: w.c, WebkitTextStroke: `${Math.max(2, Math.round(z / 28))}px #000`, paintOrder: 'stroke fill',
        textShadow: `${Math.max(3, Math.round(z / 16))}px ${Math.max(3, Math.round(z / 16))}px 0 rgba(0,0,0,0.92)`};
  }
};
const blockStyle = (look: string): React.CSSProperties => {
  if (look === 'bar') return {background: 'rgba(0,0,0,0.72)', borderRadius: 10};
  if (look === 'comic') return {background: '#FFFFFF', border: '6px solid #111', borderRadius: '46%', boxShadow: '8px 8px 0 #111'};
  if (look === 'stamp') return {border: '6px solid rgba(239,68,68,0.9)', borderRadius: 6, outline: '2px solid rgba(239,68,68,0.5)', outlineOffset: 4};
  return {};
};
const blockTilt = (look: string) => (look === 'stamp' ? ' rotate(-5deg)' : look === 'hand' ? ' rotate(-2deg)' : '');

// soft drop flash (BiBi Nov 24): peak opacity and length in frames
export const DROP_FLASH_OPACITY = 0.6;
export const DROP_FLASH_FRAMES = 2;
// scene change flash (ref1 ~7s: flash + whoosh into a new place / time): a little longer than the drop flash
export const SCENE_FLASH_OPACITY = 0.85;
export const SCENE_FLASH_FRAMES = 4;

const ActionClip: React.FC<{src: string; kind?: string}> = ({src, kind}) => {
  const frame = useCurrentFrame();
  // pro-edit hard cuts on the beat with a slight 1.04 crop-in; the post-drop flurry gets a quick punch-in
  const zoom = kind === 'flurry'
    ? interpolate(frame, [0, 5], [1.1, 1.04], {extrapolateRight: 'clamp'})
    : 1.04;
  const flash = 0;
  return (
    <AbsoluteFill>
      <OffthreadVideo src={staticFile(src)} muted style={{width: '100%', height: '100%', transform: `scale(${zoom})`}} />
      {flash > 0 && <AbsoluteFill style={{backgroundColor: '#fff', opacity: flash}} />}
    </AbsoluteFill>
  );
};

const Caption: React.FC<{ev: CapEvent; t: number; frame: number; fps: number; font: string; fontKey: string; look: string}> = ({ev, t, frame, fps, font, fontKey, look}) => {
  const f0 = Math.round(ev.start * fps);
  const glow = look === 'glow';
  // pro-edit pop 80% -> 100% (shadow looks); reference glow pops 1.2 -> 1.0
  const pop = spring({frame: frame - f0, fps, config: {damping: 13, stiffness: 280}, durationInFrames: glow ? 6 : 5});
  const scale = look === 'ref' ? 1 : glow ? 1.2 - 0.2 * pop : 0.8 + 0.2 * pop;   // ref: instant pop, no zoom
  const shake = ev.punch ? `translate(${Math.sin(frame * 2.3) * 5}px, ${Math.cos(frame * 3.1) * 4}px)` : '';
  const origin = ev.align === 'left' ? 'left center' : ev.align === 'right' ? 'right center' : 'center';
  return (
    <div style={{position: 'absolute', left: ev.x, top: ev.y, width: ev.w, height: ev.h, padding: ev.pad, boxSizing: 'border-box',
      transform: `scale(${scale}) ${shake}${blockTilt(look)}`, transformOrigin: origin, zIndex: 25, ...blockStyle(look),
      display: 'flex', flexDirection: 'column', gap: 6, justifyContent: 'center'}}>
      {ev.lines.map((ln, li) => (
        <div key={li} style={{display: 'flex', alignItems: 'baseline', gap: ln.sp, height: ln.h,
          justifyContent: ev.align === 'left' ? 'flex-start' : ev.align === 'right' ? 'flex-end' : 'center'}}>
          {ln.words.map((w, wi) => {
            const spoken = t >= w.s - 0.04; // word-level reveal = lip sync
            const nxt = ln.words[wi + 1] || (ev.lines[li + 1] || {words: []}).words[0];
            const active = spoken && (nxt ? t < nxt.s - 0.04 : true);
            const style: React.CSSProperties = glow
              ? {color: w.c, textShadow: `0 0 15px ${w.c}, 0 0 5px ${w.c}, 0 4px 10px rgba(0,0,0,0.95)`, fontWeight: 800}
              : lookStyle(look, w, active, spoken, wi + li * 3);
            // karaoke shows the whole line from the start (dim), every other look reveals word by word
            const visible = look === 'karaoke' ? true : spoken;
            let txt = w.t;
            if (look === 'typewriter' && spoken && w.e && w.e > w.s) {   // typed letter by letter while it is said
              const k = Math.ceil(txt.length * Math.min(1, Math.max(0.15, (t - w.s) / Math.max(0.12, w.e - w.s))));
              txt = txt.slice(0, k) + (active ? '\u258C' : '');
            }
            return (
              <span key={wi} style={{fontFamily: font, fontWeight: WEIGHT[fontKey] || 400, fontSize: w.size, lineHeight: 1,
                whiteSpace: 'nowrap', letterSpacing: `${ev.ls || 0}em`, fontStyle: ITALIC_FONTS.has(fontKey) ? 'italic' : 'normal', ...style, opacity: visible ? 1 : 0}}>{txt}</span>
            );
          })}
        </div>
      ))}
    </div>
  );
};

export const JuraijEdit: React.FC<JuraijProps> = (p) => {
  const frame = useCurrentFrame();
  const {fps, durationInFrames} = useVideoConfig();
  const DF = p.dialogueFrom || 0;
  const D = p.dialogueFrames;
  const font = FONT[p.captionFont] || FONT.anton;
  const pic = p.picture || {x: 0, y: 0, w: 1080, h: 1350};
  const bannerTop = Math.max(0, Math.round(pic.y) - BANNER_H);

  // intro montage from frame 0, dialogue at DF, post-drop montage right after the dialogue (no end card)
  let icur = 0;
  const intro = (p.introClips || []).map((src, i) => {
    const len = Math.max(1, Math.round((p.introFrames || [])[i] || 0.45 * fps));
    const from = icur;
    icur += len;
    return {src, from, len};
  });
  let cursor = DF + D;
  const seqs = p.actionClips.map((src, i) => {
    const len = Math.max(1, Math.round(p.actionFrames[i] || 0.45 * fps));
    const from = cursor;
    cursor += len;
    return {src, from, len};
  });
  const scenes = p.scenes || [];
  const scene = scenes.find((s) => frame >= s.from && frame < s.from + s.frames);
  const inDialogue = frame >= DF && frame < DF + D;   // D ends on the punch word: no caption after it
  const capFrom = scene ? scene.from : DF;
  const tRel = (frame - capFrom) / fps;   // caption times are relative to the scene / dialogue clip

  // captions only during the conversations (no opening question / hook caption, never after the drop)
  const capList = scene ? scene.captions : p.captions;
  const cap = inDialogue ? capList.find((c) => tRel >= c.start && tRel < c.end) : undefined;
  const flashAt = (p.sceneFlashFrames || []).find((f) => frame >= f && frame < f + SCENE_FLASH_FRAMES);

  return (
    <AbsoluteFill style={{backgroundColor: '#000'}}>
      {/* Intro: beat-synced montage, music at full level */}
      {intro.map((s, i) => (
        <Sequence key={`i${i}`} from={s.from} durationInFrames={s.len}>
          <ActionClip src={s.src} kind="beat" />
        </Sequence>
      ))}

      {/* Story edit: separate conversations back to back (pre-graded, no crop, blurred fill), music ducked */}
      {scenes.map((s, i) => (
        <Sequence key={`s${i}`} from={s.from} durationInFrames={s.frames}>
          <OffthreadVideo src={staticFile(s.src)} volume={1} style={{width: '100%', height: '100%'}} />
          {(s.inserts || []).map((x, j) => (
            <Sequence key={`x${j}`} from={x.at} durationInFrames={x.frames}>
              <AbsoluteFill style={{zIndex: 2}}>
                <OffthreadVideo src={staticFile(x.src)} muted style={{width: '100%', height: '100%'}} />
              </AbsoluteFill>
            </Sequence>
          ))}
        </Sequence>
      ))}

      {/* Legacy single dialogue clip (only when no scenes are given) */}
      {!scenes.length && p.dialogueSrc && D > 0 ? (
        <Sequence from={DF} durationInFrames={D}>
          <OffthreadVideo src={staticFile(p.dialogueSrc)} volume={1} style={{width: '100%', height: '100%'}} />
        </Sequence>
      ) : null}

      {/* After the drop: fast beat-synced montage, music only, to the end */}
      {seqs.map((s, i) => (
        <Sequence key={i} from={s.from} durationInFrames={s.len}>
          <ActionClip src={s.src} kind={(p.actionKinds || [])[i]} />
        </Sequence>
      ))}

      {/* Drop flash on the punch word: soft 60% white for 2 frames (BiBi, Nov 24; was 100% for 4 frames) */}
      {frame >= p.dropFrame && frame < p.dropFrame + DROP_FLASH_FRAMES && (
        <AbsoluteFill style={{backgroundColor: '#fff', zIndex: 30,
          opacity: interpolate(frame - p.dropFrame, [0, DROP_FLASH_FRAMES], [DROP_FLASH_OPACITY, 0])}} />
      )}

      {/* Scene change flash (conversation 1 -> 2): same soft white as the drop flash, whoosh leads into it */}
      {flashAt !== undefined && (
        <AbsoluteFill style={{backgroundColor: '#fff', zIndex: 30,
          opacity: interpolate(frame - flashAt, [0, SCENE_FLASH_FRAMES], [SCENE_FLASH_OPACITY, 0])}} />
      )}

      {/* White top hook banner, black bold title — whole video. It sits directly ON TOP of the movie picture
          (bottom edge = top edge of the picture, no blurred gap between them; BiBi Dec 4). A picture that starts
          higher than the banner height keeps the banner at the very top, as before. */}
      <div style={{position: 'absolute', top: bannerTop, left: 0, right: 0, height: BANNER_H, background: '#FFFFFF',
        display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 20}}>
        <span style={{color: '#000', fontSize: 54, fontWeight: 800, fontFamily: FONT.playfair, padding: '0 30px', textAlign: 'center'}}>
          “{p.hook}”
        </span>
      </div>

      {/* Word-synced, speaker-side captions (phase 1 only) */}
      {cap ? <Caption ev={cap} t={tRel} frame={frame - capFrom} fps={fps} font={font} fontKey={p.captionFont} look={p.captionLook} /> : null}

      {/* RIYIO watermark INSIDE the picture, bottom-center: small and glass-like (very transparent white,
          thin bright edge + soft glow, no hard shadow) so it reads but never pulls the eye */}
      <div style={{position: 'absolute', left: pic.x, width: pic.w, top: pic.y + pic.h - pic.h * 0.05 - p.wmSize,
        height: p.wmSize * 1.2, textAlign: 'center', zIndex: 18, fontFamily: FONT.anton, fontSize: p.wmSize,
        lineHeight: 1.2, letterSpacing: Math.max(1, Math.round(p.wmSize * 0.12)),
        color: `rgba(255,255,255,${p.wmOpacity ?? 0.3})`,
        WebkitTextStroke: `0.5px rgba(255,255,255,${Math.min(0.5, (p.wmOpacity ?? 0.3) * 0.7)})`,
        textShadow: `0 0 ${Math.max(3, Math.round(p.wmSize * 0.3))}px rgba(255,255,255,0.14), 0 1px 2px rgba(0,0,0,0.12)`}}>
        RIYIO
      </div>

      {/* Audio: one song the whole video — full in the intro, ducked (bedVolume ~-11 dB) under the dialogue,
          back to full exactly on the punch word (drop) and through the montage */}
      {p.musicSrc ? (
        <Audio src={staticFile(p.musicSrc)}
          volume={(f) => {
            const duck = p.bedVolume;
            const a = interpolate(f, [Math.max(0, DF - 6), Math.max(1, DF)], [1, duck], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
            const back = f >= p.dropFrame ? interpolate(f, [p.dropFrame, p.dropFrame + 2], [duck, 1], {extrapolateRight: 'clamp'}) : a;
            const tail = interpolate(f, [durationInFrames - 6, durationInFrames], [1, 0.6], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
            return (DF > 0 ? back : (f >= p.dropFrame ? 1 : duck)) * tail;
          }} />
      ) : null}
      {p.bedSrc ? (
        <Sequence from={0} durationInFrames={Math.max(1, p.dropFrame + 3)}>
          <Audio src={staticFile(p.bedSrc)}
            volume={(f) => p.bedVolume * interpolate(f, [0, Math.max(1, p.dropFrame), Math.max(2, p.dropFrame + 3)], [1, 1, 0], {extrapolateRight: 'clamp'})} />
        </Sequence>
      ) : null}
      {p.dropSrc ? (
        <Sequence from={p.dropFrame}>
          <Audio src={staticFile(p.dropSrc)}
            volume={(f) => interpolate(f + p.dropFrame, [durationInFrames - 6, durationInFrames], [1, 0.6], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'})} />
        </Sequence>
      ) : null}
      {/* hit SFX on the drop + hero cuts (strongest shots), whoosh into each hero cut */}
      {p.hitSrc ? (p.hitFrames && p.hitFrames.length ? p.hitFrames : [p.dropFrame]).map((f, i) => (
        <Sequence key={`h${i}`} from={f} durationInFrames={21}>
          <Audio src={staticFile(p.hitSrc)} volume={f === p.dropFrame ? 0.9 : 0.55} />
        </Sequence>
      )) : null}
      {p.whooshSrc ? (p.whooshFrames || []).map((f, i) => (
        <Sequence key={`w${i}`} from={Math.max(0, f)} durationInFrames={14}>
          <Audio src={staticFile(p.whooshSrc)} volume={0.35} />
        </Sequence>
      )) : null}
    </AbsoluteFill>
  );
};
