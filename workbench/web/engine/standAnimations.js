// Adapted from eidolon-sc (https://github.com/Sallyn0225/eidolon-sc), frontend/src/lib/standAnimations.ts
// Copyright (C) ZHOU QIAOFEI and the eidolon-sc contributors.
// Licensed under the GNU AGPL v3.0 or later; see LICENSE.txt in this folder and THIRD_PARTY_NOTICES.md.
// Modified 2026-11 for kaibun-director: TypeScript to a browser JavaScript module, wired to the stage timeline.
// What the stand should look like (the stand direction, spec「立绘指令」) and which of an
// outfit's animations show it on each track (spec「选动画」). Every fallback lives here, in one
// pure function; the engine only plays what it is given.
/** How she looks when a call starts. */
export const CALM = { mood: "calm", speaking: false, looking: false, nod: null };
/** Body animations for each emotion, the first the outfit has being played; `wait` if none. */
const BODY = {
    calm: ["wait"],
    happy: ["smile1", "smile2"],
    shy: ["shy1", "shy2", "smile2"],
    surprised: ["surp1", "surp2"],
    sad: ["sad1", "sad2"],
    angry: ["anger1", "anger2"],
    thinking: ["think", "think1", "think2", "wait4", "wait"],
};
/** Faces for each emotion; `blank` if none, the face `face_wait` being only for `wait` bodies. */
const FACE = {
    calm: ["face_wait"],
    happy: ["face_smile", "face_smile1", "face_smile2"],
    shy: ["face_shy", "face_shy2"],
    surprised: ["face_surp"],
    sad: ["face_sad"],
    angry: ["face_anger", "face_anger1", "face_anger2"],
    thinking: ["face_serious"],
};
/** The `<k>` of each emotion's talking mouth, `lip_<k>`. */
const LIP = {
    calm: "wait",
    happy: "smile",
    shy: "shy",
    surprised: "surp",
    sad: "sad",
    angry: "anger",
    thinking: "serious",
};
/**
 * Which animations show `direction` in an outfit with these `animations` (name → duration in
 * seconds). With reduced motion the body is always `wait`; faces, mouth, nods and gaze go on.
 */
export function pickAnimations(direction, animations, reducedMotion) {
    const pick = (names) => names.find((name) => animations.has(name));
    const { mood, nod } = direction;
    const k = LIP[mood];
    const positive=["happy","shy"].includes(mood);
    const alternatives=positive?["lip_smile","lip_joy","lip_wait"]:["lip_serious","lip_sad","lip_wait","lip_jito","lip_anger"];
    const mouth = pick([`lip_${k}`, `lip_${k}1`, `lip_${k}2`,...alternatives]) ?? anyMouth(animations,!positive);
    const nodding = nod && pick([nod.kind, `${nod.kind}2`]);
    return {
        body: reducedMotion ? "wait" : (animations.has(direction.body)?direction.body:(pick(BODY[mood]) ?? "wait")),
        face: animations.has(direction.face)?direction.face:(pick(FACE[mood]) ?? "blank"),
        mouth: mouth ? { name: mouth, open: direction.speaking } : null,
        nod: nod && nodding ? { ...nod, name: nodding, id: nod.id } : null,
        eye: direction.gaze&&animations.has('eye_'+direction.gaze)?'eye_'+direction.gaze:direction.looking && animations.has("eye_front") ? "eye_front" : null,
    };
}
/** Any talking mouth that moves: not a still `lip_*_s`, nor `lip_a`. */
function anyMouth(animations,excludeSmile=false) {
    for (const [name, duration] of animations)
        if (name.startsWith("lip_") && !/_s\d*$/.test(name) && name !== "lip_a" && duration > 0 && !(excludeSmile&&/smile|joy/.test(name)))
            return name;
    return undefined;
}
