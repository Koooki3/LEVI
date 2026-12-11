import { render, setupDom } from "@/components/ds/__tests__/dom";
import { act } from "react";
import {
  advanceInSteps,
  installApplicationClock,
  installDomApplicationClock,
} from "./application-clock";
import {
  afterAll,
  afterEach,
  beforeAll,
  describe,
  expect,
  test,
} from "bun:test";
import en from "@/i18n/en.json";
import zh from "@/i18n/zh.json";
import { LocaleProvider } from "@/components/levi-locale";
import { MIC_CHOICE_KEY, MIC_SEEN_KEY } from "../mic-choice";
import { SpeechPanel } from "../speech-panel";
import type { VoiceRun } from "../use-voice-run";
import { button, choose, nothing, refused, type } from "./actions-helpers";
import {
  KNOWN,
  RESTRICTED,
  TENNIS,
  TENNIS_SAID,
  asHeard,
  candidate,
  captureFactory,
  deferred,
  fakeSpeechApi,
  generated,
  heardAnswer,
  installFakeAudio,
  matchA,
  matchB,
  matchC,
  matchNothing,
  matchV,
  matchedAnswer,
  ok,
  statusAnswer,
  taskSetOf,
  taskStep,
  translation,
  type FakeAudio,
  type FakeDevice,
  type Script,
} from "./speech-fixtures";

// Install after React loads so its captured host clocks stay real. The
// application clock stays through cleanup; restore it before the DOM globals go.
let clock: ReturnType<typeof installApplicationClock>;
beforeAll(() => {
  clock = installDomApplicationClock();
});
afterAll(() => clock.restore());
setupDom();

const ALL_MODEL = "pi05_fr3_all_step49999";
const SP_MODEL = "pi05_fr3_sp_v1";

let audio: FakeAudio | null = null;
afterEach(() => {
  audio?.restore();
  audio = null;
  try {
    localStorage.clear();
  } catch {
    // no storage in this DOM
  }
});

async function flushAll() {
  await act(async () => {
    for (let i = 0; i < 30; i += 1) await Promise.resolve();
  });
}
const advance = (ms: number) =>
  act(async () => {
    await advanceInSteps(clock, ms, async () => {
      for (let i = 0; i < 10; i += 1) await Promise.resolve();
    });
  });

const echo =
  (
    match: Record<string, unknown> | null = matchA(),
    over: Record<string, unknown> = {},
  ) =>
  (call: { requestId: string }) =>
    ok(heardAnswer(call.requestId, match, over));

async function open({
  script = {},
  modelId = ALL_MODEL,
  zhLanguage = false,
  secure = true,
  devices,
  voiceRun = null,
}: {
  script?: Script;
  modelId?: string;
  zhLanguage?: boolean;
  secure?: boolean;
  devices?: FakeDevice[];
  voiceRun?: VoiceRun | null;
} = {}) {
  audio = installFakeAudio({ secure, devices });
  if (zhLanguage) localStorage.setItem("levi-language", "zh");
  const captures = captureFactory();
  const fake = fakeSpeechApi({ transcribe: echo(), ...script });
  const used: string[] = [];
  const element = (id: string) => {
    const panel = (
      <SpeechPanel
        api={fake.api}
        modelId={id}
        onUse={(prompt) => used.push(prompt)}
        createCapture={captures.make}
        voiceRun={voiceRun}
      />
    );
    return zhLanguage ? <LocaleProvider>{panel}</LocaleProvider> : panel;
  };
  const view = await render(element(modelId));
  await flushAll();
  const h = {
    ...view,
    ...fake,
    captures,
    used,
    audio: audio!,
    setModel: async (id: string) => {
      await view.rerender(element(id));
      await flushAll();
    },
  };
  return h;
}
type H = Awaited<ReturnType<typeof open>>;

const q = (h: H, testid: string) =>
  h.host.querySelector<HTMLElement>(`[data-testid=${testid}]`);
const mic = (h: H) => q(h, "marvel0-speech-mic") as HTMLButtonElement;
const text = (h: H) => h.host.textContent ?? "";
const use = (h: H) => q(h, "marvel0-speech-use") as HTMLButtonElement | null;
const radios = (h: H) =>
  Array.from(h.host.querySelectorAll<HTMLInputElement>("input[type=radio]"));

function fire(target: Element, event: Event) {
  return act(async () => {
    target.dispatchEvent(event);
  });
}
const pointer = (target: Element, type: string, init: PointerEventInit = {}) =>
  fire(
    target,
    new PointerEvent(type, {
      pointerId: 1,
      pointerType: "mouse",
      button: 0,
      bubbles: true,
      cancelable: true,
      ...init,
    }),
  );

/** Holds the talk button for `ms`, lets the clip finish, and answers. */
async function speak(h: H, ms = 400) {
  await pointer(mic(h), "pointerdown");
  await advance(ms);
  await pointer(mic(h), "pointerup");
  await act(async () => h.captures.current.deliver());
  await flushAll();
}

/** Waits out the 800 ms before Use may be pressed. */
const armed = () => advance(800);

describe("the microphone picker", () => {
  const UGREEN = {
    deviceId: "ugreen-1",
    label: "UGREEN USB MIC-CM727 Analog Stereo",
  };
  const CAMERA = {
    deviceId: "insta-1",
    label: "Insta360 Ace Pro 2 Analog Stereo",
  };
  const remember = (device: FakeDevice) =>
    localStorage.setItem(
      MIC_CHOICE_KEY,
      JSON.stringify({ id: device.deviceId, label: device.label }),
    );
  const stored = () => {
    const raw = localStorage.getItem(MIC_CHOICE_KEY);
    return raw ? (JSON.parse(raw) as { id: string; label: string }) : null;
  };
  const select = (h: H) =>
    q(h, "marvel0-speech-mic-select") as HTMLSelectElement;
  const options = (h: H) =>
    Array.from(select(h).options).map((option) => option.textContent);

  test("lists the system default and the connected inputs without opening anything; the default is used", async () => {
    const h = await open({ devices: [CAMERA, UGREEN] });
    expect(options(h)).toEqual([
      "Default (the browser picks)",
      CAMERA.label,
      UGREEN.label,
    ]);
    expect(select(h).value).toBe("");
    expect(h.audio.getUserMediaCalls).toBe(0);
    expect(h.captures.current.device).toBeNull();
    expect(text(h)).toContain(en["marvel0.speech.mic.pick.hint"]);
    expect(q(h, "marvel0-speech-mic-missing")).toBeNull();
  });

  test("a choice goes to the capture and is remembered in this browser, never sent to LEVI", async () => {
    const h = await open({ devices: [CAMERA, UGREEN] });
    await choose(select(h), UGREEN.deviceId);
    await flushAll();
    expect(select(h).value).toBe(UGREEN.deviceId);
    expect(h.captures.current.device).toBe(UGREEN.deviceId);
    expect(stored()).toEqual({ id: UGREEN.deviceId, label: UGREEN.label });
    expect(JSON.stringify(h.calls)).not.toContain(UGREEN.deviceId);
    expect(JSON.stringify(h.calls)).not.toContain("UGREEN");
    // Back to the default: the choice is forgotten.
    await choose(select(h), "");
    await flushAll();
    expect(h.captures.current.device).toBeNull();
    expect(stored()).toBeNull();
  });

  test("a remembered input is used when the page opens", async () => {
    remember(UGREEN);
    const h = await open({ devices: [CAMERA, UGREEN] });
    expect(select(h).value).toBe(UGREEN.deviceId);
    expect(h.captures.current.device).toBe(UGREEN.deviceId);
  });

  test("a remembered input that is unplugged: the default is used and the card says so; plugged back, it is used again", async () => {
    remember(UGREEN);
    const h = await open({ devices: [CAMERA] });
    expect(select(h).value).toBe("");
    expect(h.captures.current.device).toBeNull();
    expect(q(h, "marvel0-speech-mic-missing")?.textContent).toContain(
      UGREEN.label,
    );
    expect(stored()?.id).toBe(UGREEN.deviceId);
    await act(async () => h.audio.setDevices([CAMERA, UGREEN]));
    await flushAll();
    expect(q(h, "marvel0-speech-mic-missing")).toBeNull();
    expect(select(h).value).toBe(UGREEN.deviceId);
    expect(h.captures.current.device).toBe(UGREEN.deviceId);
    // Unplugged during the session: back to the default at once.
    await act(async () => h.audio.setDevices([CAMERA]));
    await flushAll();
    expect(h.captures.current.device).toBeNull();
    expect(q(h, "marvel0-speech-mic-missing")).not.toBeNull();
  });

  test("an input found again under a new id is the same microphone, and its new id is remembered", async () => {
    remember(UGREEN);
    const moved = { deviceId: "ugreen-2", label: UGREEN.label };
    const h = await open({ devices: [CAMERA, moved] });
    expect(select(h).value).toBe("ugreen-2");
    expect(h.captures.current.device).toBe("ugreen-2");
    expect(stored()).toEqual({ id: "ugreen-2", label: UGREEN.label });
    expect(q(h, "marvel0-speech-mic-missing")).toBeNull();
  });

  test("names kept back until the microphone is allowed: the default, a hint, and the names after the first opening", async () => {
    const h = await open({ devices: [{ deviceId: "", label: "" }] });
    expect(options(h)).toEqual(["Default (the browser picks)"]);
    expect(text(h)).toContain(en["marvel0.speech.mic.pick.hidden"]);
    h.audio.setDevices([CAMERA, UGREEN], false);
    const before = h.audio.enumerateCalls;
    await act(async () =>
      h.captures.current.opened({ id: CAMERA.deviceId, label: CAMERA.label }),
    );
    await flushAll();
    expect(h.audio.enumerateCalls).toBe(before + 1);
    expect(options(h)).toEqual([
      "Default (the browser picks)",
      CAMERA.label,
      UGREEN.label,
    ]);
    expect(text(h)).not.toContain(en["marvel0.speech.mic.pick.hidden"]);
  });

  test("a remembered input stays selected while the names are kept back", async () => {
    remember(UGREEN);
    const h = await open({ devices: [{ deviceId: "", label: "" }] });
    expect(options(h)).toEqual(["Default (the browser picks)", UGREEN.label]);
    expect(select(h).value).toBe(UGREEN.deviceId);
    expect(h.captures.current.device).toBe(UGREEN.deviceId);
  });

  test("says which input the last opening used, and warns when the default replaced the chosen one", async () => {
    const h = await open({ devices: [CAMERA, UGREEN] });
    await act(async () =>
      h.captures.current.opened({ id: CAMERA.deviceId, label: CAMERA.label }),
    );
    await flushAll();
    expect(q(h, "marvel0-speech-mic-in-use")?.textContent).toContain(
      CAMERA.label,
    );
    await act(async () =>
      h.captures.current.opened({
        id: CAMERA.deviceId,
        label: CAMERA.label,
        fallback: true,
      }),
    );
    await flushAll();
    expect(q(h, "marvel0-speech-mic-fallback")?.textContent).toContain(
      CAMERA.label,
    );
    expect(q(h, "marvel0-speech-mic-in-use")).toBeNull();
    // A new choice clears what the old input said.
    await choose(select(h), UGREEN.deviceId);
    await flushAll();
    expect(q(h, "marvel0-speech-mic-fallback")).toBeNull();
  });

  test("is locked while recording", async () => {
    const h = await open({ devices: [CAMERA, UGREEN] });
    expect(select(h).disabled).toBe(false);
    await pointer(mic(h), "pointerdown");
    expect(select(h).disabled).toBe(true);
    await advance(400);
    await pointer(mic(h), "pointerup");
    await act(async () => h.captures.current.cancel());
    await flushAll();
    expect(select(h).disabled).toBe(false);
  });

  test("is locked while a recording is being sent", async () => {
    const pending = deferred<ReturnType<typeof ok>>();
    const h = await open({
      devices: [CAMERA, UGREEN],
      script: { transcribe: () => pending.promise },
    });
    await speak(h);
    expect(h.host.querySelector("[data-phase=uploading]")).not.toBeNull();
    expect(select(h).disabled).toBe(true);
    pending.resolve(ok(heardAnswer(h.calls.transcribe[0].requestId, matchA())));
    await flushAll();
    expect(select(h).disabled).toBe(false);
  });

  test("a capture made again (new props) is given the chosen input too", async () => {
    remember(UGREEN);
    const h = await open({ devices: [CAMERA, UGREEN] });
    const first = h.captures.current;
    const other = captureFactory();
    await h.rerender(
      <SpeechPanel
        api={h.api}
        modelId={ALL_MODEL}
        onUse={() => undefined}
        createCapture={other.make}
      />,
    );
    await flushAll();
    expect(first.disposed).toBe(true);
    expect(other.current.device).toBe(UGREEN.deviceId);
  });

  test("a missing input can be forgotten: the default from now on, even when it comes back", async () => {
    remember(UGREEN);
    const h = await open({ devices: [CAMERA] });
    const forget = q(h, "marvel0-speech-mic-forget") as HTMLButtonElement;
    expect(forget.textContent).toBe(en["marvel0.speech.mic.pick.forget"]);
    await act(async () => forget.click());
    await flushAll();
    expect(stored()).toBeNull();
    expect(q(h, "marvel0-speech-mic-missing")).toBeNull();
    expect(q(h, "marvel0-speech-mic-forget")).toBeNull();
    expect(select(h).value).toBe("");
    await act(async () => h.audio.setDevices([CAMERA, UGREEN]));
    await flushAll();
    expect(h.captures.current.device).toBeNull();
  });

  test("what the last opening used is cleared once that input is unplugged", async () => {
    remember(UGREEN);
    const h = await open({ devices: [CAMERA, UGREEN] });
    await act(async () =>
      h.captures.current.opened({ id: UGREEN.deviceId, label: UGREEN.label }),
    );
    await flushAll();
    expect(q(h, "marvel0-speech-mic-in-use")).not.toBeNull();
    await act(async () => h.audio.setDevices([CAMERA]));
    await flushAll();
    expect(q(h, "marvel0-speech-mic-in-use")).toBeNull();
    expect(q(h, "marvel0-speech-mic-missing")).not.toBeNull();
  });

  test("its notes appear inside one status region that is there before any note", async () => {
    remember(UGREEN);
    const h = await open({ devices: [CAMERA, UGREEN] });
    const region = q(h, "marvel0-speech-mic-status")!;
    expect(region.getAttribute("role")).toBe("status");
    expect(region.textContent).toBe("");
    await act(async () => h.audio.setDevices([CAMERA]));
    await flushAll();
    expect(q(h, "marvel0-speech-mic-status")).toBe(region);
    expect(
      region.querySelector("[data-testid=marvel0-speech-mic-missing]"),
    ).not.toBeNull();
    expect(region.querySelectorAll("[role=status]")).toHaveLength(0);
  });

  test("is not shown on a page that cannot capture, and lists nothing there", async () => {
    const h = await open({ secure: false, devices: [CAMERA] });
    expect(q(h, "marvel0-speech-mic-pick")).toBeNull();
    expect(h.audio.enumerateCalls).toBe(0);
  });

  test("speaks Chinese", async () => {
    const h = await open({ devices: [CAMERA], zhLanguage: true });
    expect(options(h)).toEqual(["默认（由浏览器决定）", CAMERA.label]);
    expect(text(h)).toContain(zh["marvel0.speech.mic.pick.label"]);
    expect(text(h)).toContain(zh["marvel0.speech.mic.pick.hint"]);
  });
});

describe("new and changed microphones", () => {
  const UGREEN = {
    deviceId: "ugreen-1",
    label: "UGREEN USB MIC-CM727 Analog Stereo",
  };
  const CAMERA = {
    deviceId: "insta-1",
    label: "Insta360 Ace Pro 2 Analog Stereo",
  };
  const NEWMIC = { deviceId: "rode-1", label: "RODE NT-USB Mini" };
  const remember = (device: FakeDevice) =>
    localStorage.setItem(
      MIC_CHOICE_KEY,
      JSON.stringify({ id: device.deviceId, label: device.label }),
    );
  const seen = (...devices: FakeDevice[]) =>
    localStorage.setItem(
      MIC_SEEN_KEY,
      JSON.stringify(devices.map((device) => `name:${device.label}`)),
    );
  const stored = () => {
    const raw = localStorage.getItem(MIC_CHOICE_KEY);
    return raw
      ? (JSON.parse(raw) as {
          id: string;
          label: string;
          replaced?: { id: string; label: string };
        })
      : null;
  };
  const select = (h: H) =>
    q(h, "marvel0-speech-mic-select") as HTMLSelectElement;
  const all = (h: H, testid: string) =>
    Array.from(h.host.querySelectorAll<HTMLElement>(`[data-testid=${testid}]`));
  const plug = async (h: H, devices: FakeDevice[]) => {
    await act(async () => h.audio.setDevices(devices));
    await flushAll();
  };

  test("the first list a browser sees is only recorded: nothing offered, nothing switched", async () => {
    const h = await open({ devices: [CAMERA, UGREEN] });
    expect(all(h, "marvel0-speech-mic-offer")).toHaveLength(0);
    expect(q(h, "marvel0-speech-mic-switched")).toBeNull();
    expect(JSON.parse(localStorage.getItem(MIC_SEEN_KEY)!)).toEqual([
      `name:${CAMERA.label}`,
      `name:${UGREEN.label}`,
    ]);
    expect(h.captures.current.device).toBeNull();
  });

  test("a swap found when the page opens: the new microphone is used and remembered, and the card says so", async () => {
    remember(UGREEN);
    seen(CAMERA, UGREEN);
    const h = await open({ devices: [CAMERA, NEWMIC] });
    expect(h.captures.current.device).toBe(NEWMIC.deviceId);
    expect(select(h).value).toBe(NEWMIC.deviceId);
    expect(stored()).toEqual({
      id: NEWMIC.deviceId,
      label: NEWMIC.label,
      replaced: { id: UGREEN.deviceId, label: UGREEN.label },
    });
    const note = q(h, "marvel0-speech-mic-switched")?.textContent ?? "";
    expect(note).toContain(NEWMIC.label);
    expect(note).toContain(UGREEN.label);
    expect(q(h, "marvel0-speech-mic-missing")).toBeNull();
    // Undo: the default from now on.
    await act(async () =>
      (q(h, "marvel0-speech-mic-forget") as HTMLButtonElement).click(),
    );
    await flushAll();
    expect(h.captures.current.device).toBeNull();
    expect(stored()).toBeNull();
    expect(q(h, "marvel0-speech-mic-switched")).toBeNull();
    expect(document.activeElement).toBe(select(h));
  });

  test("a swap while the page is open: unplug the old one, plug in the new one", async () => {
    remember(UGREEN);
    seen(CAMERA, UGREEN);
    const h = await open({ devices: [CAMERA, UGREEN] });
    expect(h.captures.current.device).toBe(UGREEN.deviceId);
    await plug(h, [CAMERA]);
    expect(q(h, "marvel0-speech-mic-missing")).not.toBeNull();
    await plug(h, [CAMERA, NEWMIC]);
    expect(h.captures.current.device).toBe(NEWMIC.deviceId);
    expect(q(h, "marvel0-speech-mic-switched")).not.toBeNull();
    expect(q(h, "marvel0-speech-mic-missing")).toBeNull();
  });

  test("an extra microphone while the chosen one is connected is offered, not taken", async () => {
    remember(UGREEN);
    seen(CAMERA, UGREEN);
    const h = await open({ devices: [CAMERA, UGREEN] });
    await plug(h, [CAMERA, UGREEN, NEWMIC]);
    expect(h.captures.current.device).toBe(UGREEN.deviceId);
    expect(
      all(h, "marvel0-speech-mic-offer").map((element) => element.textContent),
    ).toEqual([`New microphone found: ${NEWMIC.label}.`]);
    const take = q(h, "marvel0-speech-mic-use-new") as HTMLButtonElement;
    expect(take.textContent).toBe(`Use ${NEWMIC.label}`);
    await act(async () => take.click());
    await flushAll();
    expect(h.captures.current.device).toBe(NEWMIC.deviceId);
    expect(stored()?.id).toBe(NEWMIC.deviceId);
    expect(all(h, "marvel0-speech-mic-offer")).toHaveLength(0);
    expect(document.activeElement).toBe(select(h));
  });

  test("an offer can be dismissed, is not repeated after a reload, and goes when the microphone is unplugged", async () => {
    seen(CAMERA, UGREEN);
    const h = await open({ devices: [CAMERA, UGREEN, NEWMIC] });
    expect(all(h, "marvel0-speech-mic-offer")).toHaveLength(1);
    await act(async () =>
      (q(h, "marvel0-speech-mic-dismiss") as HTMLButtonElement).click(),
    );
    await flushAll();
    expect(all(h, "marvel0-speech-mic-offer")).toHaveLength(0);
    expect(h.captures.current.device).toBeNull();
    // It is seen now: plugging it out and in again offers nothing.
    await plug(h, [CAMERA, UGREEN]);
    await plug(h, [CAMERA, UGREEN, NEWMIC]);
    expect(all(h, "marvel0-speech-mic-offer")).toHaveLength(0);
  });

  test("an offered microphone that is unplugged is no longer offered", async () => {
    seen(CAMERA, UGREEN);
    const h = await open({ devices: [CAMERA, UGREEN, NEWMIC] });
    expect(all(h, "marvel0-speech-mic-offer")).toHaveLength(1);
    await plug(h, [CAMERA, UGREEN]);
    expect(all(h, "marvel0-speech-mic-offer")).toHaveLength(0);
    expect(q(h, "marvel0-speech-mic-use-new")).toBeNull();
  });

  test("a very quiet recording is still sent, and the card says how to raise the level", async () => {
    const h = await open({ devices: [CAMERA, UGREEN] });
    await pointer(mic(h), "pointerdown");
    await advance(400);
    await pointer(mic(h), "pointerup");
    await act(async () => h.captures.current.deliver({ peakDb: -38.4 }));
    await flushAll();
    expect(h.calls.transcribe).toHaveLength(1);
    expect(q(h, "marvel0-speech-mic-quiet")?.textContent).toContain(
      "peak -38 dBFS",
    );
    await armed();
    await advance(60_000);
    await pointer(mic(h), "pointerdown");
    await advance(400);
    await pointer(mic(h), "pointerup");
    await act(async () => h.captures.current.deliver({ peakDb: -8 }));
    await flushAll();
    expect(q(h, "marvel0-speech-mic-quiet")).toBeNull();
  });

  test("after a swap, the microphone chosen before is used again once it is back", async () => {
    remember(UGREEN);
    seen(CAMERA, UGREEN);
    const h = await open({ devices: [CAMERA, UGREEN] });
    await plug(h, [CAMERA]);
    await plug(h, [CAMERA, NEWMIC]);
    expect(h.captures.current.device).toBe(NEWMIC.deviceId);
    // The stand-in goes too: its absence is reported, nothing is lost.
    await plug(h, [CAMERA]);
    expect(h.captures.current.device).toBeNull();
    // The person's own microphone comes back.
    await plug(h, [CAMERA, UGREEN]);
    expect(h.captures.current.device).toBe(UGREEN.deviceId);
    expect(stored()).toEqual({ id: UGREEN.deviceId, label: UGREEN.label });
    expect(q(h, "marvel0-speech-mic-restored")?.textContent).toContain(
      UGREEN.label,
    );
    expect(q(h, "marvel0-speech-mic-missing")).toBeNull();
    expect(q(h, "marvel0-speech-mic-switched")).toBeNull();
  });

  test("a second swap still names, and goes back to, the person's own microphone", async () => {
    const HEADSET = { deviceId: "hs-1", label: "Someone's USB Headset" };
    const YETI = { deviceId: "yeti-1", label: "Blue Yeti" };
    remember(UGREEN);
    seen(CAMERA, UGREEN);
    const h = await open({ devices: [CAMERA, UGREEN] });
    await plug(h, [CAMERA]);
    await plug(h, [CAMERA, HEADSET]);
    expect(h.captures.current.device).toBe(HEADSET.deviceId);
    await plug(h, [CAMERA]);
    await plug(h, [CAMERA, YETI]);
    expect(h.captures.current.device).toBe(YETI.deviceId);
    const note = q(h, "marvel0-speech-mic-switched")?.textContent ?? "";
    expect(note).toContain(UGREEN.label);
    expect(note).not.toContain(HEADSET.label);
    expect(stored()?.replaced).toEqual({
      id: UGREEN.deviceId,
      label: UGREEN.label,
    });
    await plug(h, [CAMERA, YETI, UGREEN]);
    expect(h.captures.current.device).toBe(UGREEN.deviceId);
    // Unplugged again: "used again" no longer stands next to "not connected".
    await plug(h, [CAMERA, YETI]);
    expect(q(h, "marvel0-speech-mic-missing")).not.toBeNull();
    expect(q(h, "marvel0-speech-mic-restored")).toBeNull();
  });

  test("the microphone chosen before is used again even while the stand-in is still connected", async () => {
    remember(UGREEN);
    seen(CAMERA, UGREEN);
    const h = await open({ devices: [CAMERA, NEWMIC] });
    expect(h.captures.current.device).toBe(NEWMIC.deviceId);
    await plug(h, [CAMERA, NEWMIC, UGREEN]);
    expect(h.captures.current.device).toBe(UGREEN.deviceId);
    expect(all(h, "marvel0-speech-mic-offer")).toHaveLength(0);
  });

  test("a choice of the person's after a swap is final: the old microphone coming back changes nothing", async () => {
    remember(UGREEN);
    seen(CAMERA, UGREEN);
    const h = await open({ devices: [CAMERA, NEWMIC] });
    await choose(select(h), CAMERA.deviceId);
    await flushAll();
    expect(stored()).toEqual({ id: CAMERA.deviceId, label: CAMERA.label });
    await plug(h, [CAMERA, NEWMIC, UGREEN]);
    expect(h.captures.current.device).toBe(CAMERA.deviceId);
    expect(q(h, "marvel0-speech-mic-restored")).toBeNull();
  });

  test("plugging the new microphone in first, then unplugging the old one, also switches", async () => {
    remember(UGREEN);
    seen(CAMERA, UGREEN);
    const h = await open({ devices: [CAMERA, UGREEN] });
    await plug(h, [CAMERA, UGREEN, NEWMIC]);
    expect(all(h, "marvel0-speech-mic-offer")).toHaveLength(1);
    expect(h.captures.current.device).toBe(UGREEN.deviceId);
    await plug(h, [CAMERA, NEWMIC]);
    expect(h.captures.current.device).toBe(NEWMIC.deviceId);
    expect(q(h, "marvel0-speech-mic-switched")).not.toBeNull();
    expect(all(h, "marvel0-speech-mic-offer")).toHaveLength(0);
  });

  test("the very-quiet note goes when the next recording starts", async () => {
    const h = await open({ devices: [CAMERA, UGREEN] });
    await pointer(mic(h), "pointerdown");
    await advance(400);
    await pointer(mic(h), "pointerup");
    await act(async () => h.captures.current.deliver({ peakDb: -40 }));
    await flushAll();
    expect(q(h, "marvel0-speech-mic-quiet")).not.toBeNull();
    await armed();
    await advance(60_000);
    await pointer(mic(h), "pointerdown");
    await flushAll();
    expect(q(h, "marvel0-speech-mic-quiet")).toBeNull();
  });

  test("a fallback warning stays when the chosen microphone is found again during that opening", async () => {
    // Names kept back at load, the remembered one connected under a new id:
    // the exact id fails, the default opens, then the names reveal the move.
    remember(UGREEN);
    const moved = { deviceId: "ugreen-2", label: UGREEN.label };
    const h = await open({ devices: [{ deviceId: "", label: "" }] });
    h.audio.setDevices([CAMERA, moved], false);
    await act(async () =>
      h.captures.current.opened({
        id: CAMERA.deviceId,
        label: CAMERA.label,
        fallback: true,
      }),
    );
    await flushAll();
    expect(h.captures.current.device).toBe("ugreen-2");
    expect(q(h, "marvel0-speech-mic-fallback")?.textContent).toContain(
      CAMERA.label,
    );
  });
});

describe("what the card always says", () => {
  const SENTENCE =
    "Voice cannot stop or pause the robot. Use the physical e-stop.";
  const ZH_SENTENCE = "语音不能让机械臂停下或暂停，请按物理急停。";

  test("the e-stop sentence is in both catalogues, word for word", () => {
    expect(en["marvel0.speech.no_estop"]).toBe(SENTENCE);
    expect(zh["marvel0.speech.no_estop"]).toBe(ZH_SENTENCE);
  });

  test("the e-stop sentence stays on the card in every state", async () => {
    const pending = deferred<ReturnType<typeof ok>>();
    const h = await open({ script: { transcribe: () => pending.promise } });
    const here = () => q(h, "marvel0-speech-estop")?.textContent ?? "";
    expect(here()).toContain(SENTENCE); // idle
    await pointer(mic(h), "pointerdown");
    expect(h.host.querySelector("[data-phase=recording]")).not.toBeNull();
    expect(here()).toContain(SENTENCE); // recording
    await advance(400);
    await pointer(mic(h), "pointerup");
    await act(async () => h.captures.current.deliver());
    expect(h.host.querySelector("[data-phase=uploading]")).not.toBeNull();
    expect(here()).toContain(SENTENCE); // uploading
    pending.resolve(ok(heardAnswer(h.calls.transcribe[0].requestId, matchA())));
    await flushAll();
    expect(h.host.querySelector("[data-phase=proposal]")).not.toBeNull();
    expect(here()).toContain(SENTENCE); // proposal
  });

  test("it stays when the card is off, unreadable or without a microphone, and in Chinese", async () => {
    const closed = await open({
      script: {
        status: ok(
          statusAnswer({ gate: { allowed: false, reasons: ["arm_in_use"] } }),
        ),
      },
    });
    expect(text(closed)).toContain(SENTENCE);
    const lost = await open({ script: { status: refused(404, "http_404") } });
    expect(text(lost)).toContain(SENTENCE);
    const insecure = await open({ secure: false });
    expect(text(insecure)).toContain(SENTENCE);
    const chinese = await open({ zhLanguage: true });
    expect(text(chinese)).toContain(ZH_SENTENCE);
  });

  test("no sentence of the card says the page listens", async () => {
    const h = await open();
    await speak(h);
    const lines = Object.entries(en).filter(([key]) =>
      key.startsWith("marvel0.speech."),
    );
    expect(lines.length).toBeGreaterThan(50);
    for (const [key, value] of lines)
      expect(value, key).not.toMatch(/listen|hear.*command/i);
    expect(text(h)).not.toMatch(/listening/i);
  });
});

describe("opening the card", () => {
  test("refreshes passive state and asks for nothing else: no microphone, no clip, no write", async () => {
    const h = await open();
    await advance(120_000);
    expect(h.calls.status).toBe(5);
    expect(h.calls.transcribe).toHaveLength(0);
    expect(h.calls.match).toHaveLength(0);
    expect(h.calls.release).toBe(0);
    expect(h.audio.getUserMediaCalls).toBe(0);
    expect(mic(h).disabled).toBe(false);
  });

  test("a closed gate switches the card off and says why; a press starts nothing", async () => {
    const h = await open({
      script: {
        status: ok(
          statusAnswer({
            gate: {
              allowed: false,
              reasons: ["client_connected", "gpu_insufficient"],
            },
          }),
        ),
      },
    });
    expect(mic(h).disabled).toBe(true);
    expect(text(h)).toContain(en["marvel0.speech.gate.client_connected"]);
    expect(text(h)).toContain(en["marvel0.speech.gate.gpu_insufficient"]);
    await pointer(mic(h), "pointerdown");
    await advance(500);
    expect(h.captures.current.starts).toBe(0);
    expect(h.audio.getUserMediaCalls).toBe(0);
  });

  test("an unavailable state switches it off with the server's reason in words", async () => {
    const h = await open({
      script: {
        status: ok(
          statusAnswer({
            state: "unavailable",
            reason: { code: "speech_manifest_mismatch", text: "files differ" },
          }),
        ),
      },
    });
    expect(mic(h).disabled).toBe(true);
    expect(text(h)).toContain(en["marvel0.err.speech.manifest_mismatch"]);
  });

  test("a voice input that is not installed gets a one-line install hint", async () => {
    const h = await open({
      script: {
        status: ok(
          statusAnswer({
            state: "unavailable",
            installed: { worker: false, model: false },
          }),
        ),
      },
    });
    expect(mic(h).disabled).toBe(true);
    expect(q(h, "marvel0-speech-install")?.textContent).toBe(
      en["marvel0.speech.install"],
    );
    expect(en["marvel0.speech.install"]).toContain("integrations/stt/setup.sh");
  });

  test("a state that cannot be read keeps it off, and Check again reads it once more", async () => {
    let answer = refused(503, "site_missing");
    const h = await open({ script: { status: () => answer } });
    expect(mic(h).disabled).toBe(true);
    expect(text(h)).toContain(en["marvel0.speech.status_failed"]);
    answer = ok(statusAnswer()) as never;
    await act(async () => button(h.host, "Check again")!.click());
    await flushAll();
    expect(h.calls.status).toBe(2);
    expect(mic(h).disabled).toBe(false);
  });

  test("a page that is not a secure context says where to open LEVI and never reaches for the microphone", async () => {
    const h = await open({ secure: false });
    expect(mic(h).disabled).toBe(true);
    expect(text(h)).toContain("http://127.0.0.1:7860");
    expect(text(h)).toContain("http://localhost:7860");
    expect(text(h)).toContain(en["marvel0.speech.mic.insecure"]);
    await pointer(mic(h), "pointerdown");
    expect(h.audio.getUserMediaCalls).toBe(0);
  });

  test("speaks the reasons in Chinese when the page is Chinese", async () => {
    const h = await open({
      zhLanguage: true,
      script: {
        status: ok(
          statusAnswer({ gate: { allowed: false, reasons: ["arm_in_use"] } }),
        ),
      },
    });
    await flushAll();
    expect(text(h)).toContain(zh["marvel0.speech.gate.arm_in_use"]);
    expect(text(h)).toContain(zh["marvel0.speech.title"]);
  });
});

describe("a recording", () => {
  test("says what is happening while it holds, then sends one clip as audio/wav for the model of the form", async () => {
    const h = await open();
    await pointer(mic(h), "pointerdown");
    expect(mic(h).getAttribute("aria-pressed")).toBe("true");
    expect(q(h, "marvel0-speech-status")?.textContent).toBe(
      en["marvel0.speech.state.recording"],
    );
    await advance(400);
    await pointer(mic(h), "pointerup");
    await act(async () => h.captures.current.deliver());
    await flushAll();
    expect(h.calls.transcribe).toHaveLength(1);
    const call = h.calls.transcribe[0];
    expect(call.modelId).toBe(ALL_MODEL);
    expect(call.requestId).toMatch(/^[A-Za-z0-9._:-]{8,80}$/);
    expect(call.clip.type).toBe("audio/wav");
    expect(h.audio.getUserMediaCalls).toBe(0); // the fake capture asked for nothing
  });

  test("a press while the microphone is being opened says to allow it", async () => {
    const h = await open();
    await act(async () =>
      h.captures.current.events.onState?.("requesting", "idle"),
    );
    expect(q(h, "marvel0-speech-status")?.textContent).toBe(
      en["marvel0.speech.state.opening"],
    );
  });

  test("a problem of the microphone is said in its own words, with the addresses LEVI must be opened under", async () => {
    const h = await open();
    await pointer(mic(h), "pointerdown");
    await act(async () => h.captures.current.fail("denied"));
    const problem = q(h, "marvel0-speech-problem")!;
    expect(problem.getAttribute("data-kind")).toBe("denied");
    expect(problem.textContent).toContain(en["marvel0.speech.mic.denied"]);
    expect(problem.textContent).toContain("http://127.0.0.1:7860");
    await act(async () => h.captures.current.fail("busy"));
    expect(q(h, "marvel0-speech-problem")?.textContent).toContain(
      en["marvel0.speech.mic.busy"],
    );
    expect(q(h, "marvel0-speech-proposal")).toBeNull();
  });

  test("a result without speech is a notice with its reason, not an error and not a proposal", async () => {
    for (const reason of [
      "no_speech",
      "language",
      "low_confidence",
      "empty",
      "too_short",
    ]) {
      const h = await open({
        script: {
          transcribe: (call) =>
            ok(
              heardAnswer(call.requestId, null, {
                heard: false,
                reason,
                transcript: "",
                language: null,
              }),
            ),
        },
      });
      await speak(h);
      const notice = q(h, "marvel0-speech-notice")!;
      expect(notice.textContent, reason).toBe(
        en[`marvel0.speech.heard.${reason}` as keyof typeof en],
      );
      expect(q(h, "marvel0-speech-proposal")).toBeNull();
      expect(q(h, "marvel0-speech-problem")).toBeNull();
    }
  });

  test("a refusal of the server is said in words and the state is read again", async () => {
    const h = await open({
      script: {
        transcribe: () =>
          refused(409, "speech_gpu_insufficient", { free_mib: 100 }),
      },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-problem")?.textContent).toContain(
      en["marvel0.err.speech.gpu_insufficient"],
    );
    expect(h.calls.status).toBe(2);
    expect(q(h, "marvel0-speech-proposal")).toBeNull();
  });

  test("busy, no answer, and an answer in a format it does not know each say so", async () => {
    const busy = await open({
      script: { transcribe: () => refused(429, "speech_busy") },
    });
    await speak(busy);
    expect(text(busy)).toContain(en["marvel0.err.speech.busy"]);
    const lost = await open({
      script: { transcribe: () => nothing("fetch failed") },
    });
    await speak(lost);
    expect(text(lost)).toContain(en["marvel0.err.network"]);
    const odd = await open({
      script: { transcribe: () => ok({ hello: "world" }) },
    });
    await speak(odd);
    expect(text(odd)).toContain(en["marvel0.err.speech.format"]);
    expect(q(odd, "marvel0-speech-proposal")).toBeNull();
  });

  test("an answer to another request id is not shown", async () => {
    const h = await open({
      script: {
        transcribe: () => ok(heardAnswer("req-someone-else", matchA())),
      },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-proposal")).toBeNull();
    expect(text(h)).toContain(en["marvel0.err.speech.format"]);
  });

  test("a recording that the 10 s limit ended says the end may be missing", async () => {
    const h = await open();
    await pointer(mic(h), "pointerdown");
    await act(async () => h.captures.current.deliver({ truncated: true }));
    await flushAll();
    expect(text(h)).toContain("Recording stopped by itself at 10 s");
  });

  test("the talk button draws the level bar from the capture's samples", async () => {
    const h = await open();
    await pointer(mic(h), "pointerdown");
    await act(async () =>
      h.captures.current.events.onLevel?.({ rmsDb: -30, peakDb: -30 }),
    );
    await advance(50);
    const bar = h.host.querySelector<HTMLElement>(".rg-speech__meter-bar")!;
    expect(bar.style.getPropertyValue("--rg-level")).toBe("0.500");
  });
});

describe("the proposal", () => {
  test("tier A: one sentence in <bdi>, the transcript with its language and model, Use only after 800 ms", async () => {
    const h = await open({
      script: {
        transcribe: echo(
          matchA(KNOWN[2], {
            best: candidate(KNOWN[2], {
              fixes: [{ heard: "egplant", as: "eggplant" }],
            }),
          }),
          { transcript: "pick the egplant in the blue plate" },
        ),
      },
    });
    await speak(h);
    const proposal = q(h, "marvel0-speech-proposal")!;
    expect(proposal.getAttribute("data-view")).toBe("A");
    const best = q(h, "marvel0-speech-best")!;
    expect(best.querySelector("bdi")?.textContent).toBe(KNOWN[2]);
    expect(best.getAttribute("lang")).toBe("en");
    const heard = q(h, "marvel0-speech-transcript")!;
    expect(heard.querySelector("bdi")?.textContent).toBe(
      "pick the egplant in the blue plate",
    );
    expect(heard.getAttribute("lang")).toBe("en");
    expect(proposal.textContent).toContain(
      "Heard (English, qwen3-asr-1.7b-hf):",
    );
    expect(proposal.textContent).toContain("Read “egplant” as “eggplant”.");
    expect(button(h.host, "Use this instruction")).toBeTruthy();
    expect(button(h.host, "Not this one")).toBeTruthy();
    expect(radios(h)).toHaveLength(0);
    // Use is off, and presses do nothing, until the proposal has been on screen
    expect(use(h)!.disabled).toBe(true);
    await advance(799);
    expect(use(h)!.disabled).toBe(true);
    await act(async () => use(h)!.click());
    expect(h.used).toEqual([]);
    await advance(1);
    expect(use(h)!.disabled).toBe(false);
  });

  test("Use hands over the allowed sentence once, says that nothing has started, and leaves no proposal", async () => {
    const h = await open({
      script: {
        transcribe: echo(matchA(KNOWN[2]), {
          transcript: "pick the eggplant in the blue plate please",
        }),
      },
    });
    await speak(h);
    await armed();
    await act(async () => use(h)!.click());
    expect(h.used).toEqual([KNOWN[2]]);
    expect(h.used[0]).not.toContain("please");
    expect(q(h, "marvel0-speech-proposal")).toBeNull();
    expect(use(h)).toBeNull();
    const notice = q(h, "marvel0-speech-notice")!;
    expect(notice.getAttribute("data-kind")).toBe("used");
    expect(notice.textContent).toContain("Nothing has started");
    expect(notice.textContent).toContain(en["marvel0.cmd.btn.make"]);
    // nothing else was asked of the server
    expect(h.calls.match).toHaveLength(0);
    expect(h.calls.transcribe).toHaveLength(1);
  });

  test("Use is not the focus, and a key that ends the recording does not press it", async () => {
    const h = await open();
    mic(h).focus();
    await fire(
      mic(h),
      new KeyboardEvent("keydown", {
        key: " ",
        bubbles: true,
        cancelable: true,
      }),
    );
    await advance(400);
    await fire(
      mic(h),
      new KeyboardEvent("keyup", { key: " ", bubbles: true, cancelable: true }),
    );
    await act(async () => h.captures.current.deliver());
    await flushAll();
    expect(use(h)).not.toBeNull();
    expect(document.activeElement).toBe(mic(h));
    for (const key of [" ", "Enter"]) {
      await fire(
        use(h)!,
        new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }),
      );
      await fire(
        use(h)!,
        new KeyboardEvent("keyup", { key, bubbles: true, cancelable: true }),
      );
    }
    await act(async () => use(h)!.click());
    expect(h.used).toEqual([]);
  });

  test("expires after 60 s and cannot be used then", async () => {
    const h = await open();
    await speak(h);
    await armed();
    await advance(60_000 - 800 - 1);
    expect(q(h, "marvel0-speech-proposal")).not.toBeNull();
    expect(use(h)!.disabled).toBe(false);
    await advance(1);
    expect(q(h, "marvel0-speech-proposal")).toBeNull();
    expect(q(h, "marvel0-speech-notice")?.textContent).toBe(
      en["marvel0.speech.expired"],
    );
    expect(h.used).toEqual([]);
  });

  test("a new recording takes the proposal away at once", async () => {
    const h = await open();
    await speak(h);
    await armed();
    expect(use(h)).not.toBeNull();
    await pointer(mic(h), "pointerdown");
    expect(q(h, "marvel0-speech-proposal")).toBeNull();
    expect(use(h)).toBeNull();
  });

  test("a pending upload cannot be replaced by a second recording", async () => {
    const pending = deferred<ReturnType<typeof ok>>();
    const h = await open({ script: { transcribe: () => pending.promise } });
    await speak(h);
    const starts = h.captures.current.starts;
    expect(mic(h).disabled).toBe(true);
    await pointer(mic(h), "pointerdown");
    await pointer(mic(h), "pointerup");
    expect(h.captures.current.starts).toBe(starts);
    expect(h.calls.transcribe).toHaveLength(1);
    expect(h.calls.transcribe[0].signal?.aborted).toBe(false);
    pending.resolve(ok(heardAnswer(h.calls.transcribe[0].requestId, matchA())));
    await flushAll();
    expect(mic(h).disabled).toBe(false);
    expect(q(h, "marvel0-speech-best")?.textContent).toBe(KNOWN[2]);
  });

  test("switching the model revalidates the proposal against the new model's list", async () => {
    const pending = deferred<ReturnType<typeof ok>>();
    const h = await open({
      script: {
        transcribe: echo(matchA(KNOWN[2])),
        match: () => pending.promise,
      },
    });
    await speak(h);
    await armed();
    expect(use(h)!.disabled).toBe(false);
    await h.setModel(SP_MODEL);
    // asked again, with the new model, and frozen meanwhile
    expect(h.calls.match).toHaveLength(1);
    expect(h.calls.match[0]).toMatchObject({
      modelId: SP_MODEL,
      transcript: "pick the eggplant in the blue plate",
    });
    expect(use(h)!.disabled).toBe(true);
    expect(q(h, "marvel0-speech-proposal")?.getAttribute("aria-busy")).toBe(
      "true",
    );
    expect(q(h, "marvel0-speech-status")?.textContent).toBe(
      en["marvel0.speech.state.checking"],
    );
    // the restricted model knows two sentences, and the eggplant is not one of them
    pending.resolve(
      ok(matchedAnswer(matchC({ family: "restricted", allowed: RESTRICTED }))),
    );
    await flushAll();
    expect(q(h, "marvel0-speech-proposal")?.getAttribute("data-view")).toBe(
      "list",
    );
    expect(radios(h).map((r) => r.value)).toEqual(RESTRICTED);
    expect(q(h, "marvel0-speech-best")).toBeNull();
    expect(text(h)).toContain(en["marvel0.speech.family.restricted"]);
    // the new proposal has to be read again before it can be used
    expect(use(h)!.disabled).toBe(true);
  });

  test("a model switched while the clip is on its way gets the new model's match", async () => {
    const pending = deferred<ReturnType<typeof ok>>();
    const h = await open({
      script: {
        transcribe: () => pending.promise,
        match: () =>
          ok(
            matchedAnswer(
              matchC({ family: "restricted", allowed: RESTRICTED }),
            ),
          ),
      },
    });
    await speak(h);
    await h.setModel(SP_MODEL);
    pending.resolve(
      ok(heardAnswer(h.calls.transcribe[0].requestId, matchA(KNOWN[2]))),
    );
    await flushAll();
    expect(h.calls.match).toHaveLength(1);
    expect(h.calls.match[0].modelId).toBe(SP_MODEL);
    expect(radios(h).map((r) => r.value)).toEqual(RESTRICTED);
    expect(q(h, "marvel0-speech-best")).toBeNull();
  });
});

describe("the tiers", () => {
  test("A: 'Not this one' shows the whole list with nothing chosen", async () => {
    const h = await open();
    await speak(h);
    await armed();
    await act(async () => button(h.host, "Not this one")!.click());
    expect(q(h, "marvel0-speech-proposal")?.getAttribute("data-view")).toBe(
      "list",
    );
    expect(radios(h).map((r) => r.value)).toEqual(KNOWN);
    expect(radios(h).some((r) => r.checked)).toBe(false);
    expect(use(h)!.disabled).toBe(true);
    await act(async () => radios(h)[0].click());
    expect(use(h)!.disabled).toBe(false);
    await act(async () => use(h)!.click());
    expect(h.used).toEqual([KNOWN[0]]);
  });

  test("B: three choices, none chosen, 'Use selected' only after one is picked", async () => {
    const h = await open({ script: { transcribe: echo(matchB()) } });
    await speak(h);
    const view = q(h, "marvel0-speech-proposal")!;
    expect(view.getAttribute("data-tier")).toBe("B");
    expect(radios(h)).toHaveLength(3);
    expect(radios(h).map((r) => r.value)).toEqual([
      KNOWN[1],
      KNOWN[0],
      KNOWN[2],
    ]);
    expect(radios(h).some((r) => r.checked)).toBe(false);
    expect(button(h.host, "Use this instruction")).toBeUndefined();
    expect(q(h, "marvel0-speech-differences")?.textContent).toContain(
      "Colour: you said “red”",
    );
    await armed();
    expect(use(h)!.disabled).toBe(true); // nothing picked
    await act(async () => radios(h)[2].click());
    expect(radios(h)[2].checked).toBe(true);
    expect(use(h)!.disabled).toBe(false);
    await act(async () => use(h)!.click());
    expect(h.used).toEqual([KNOWN[2]]);
  });

  test("B: 'None of these' shows the whole allowed list", async () => {
    const h = await open({
      script: {
        transcribe: echo(
          matchB({ allowed: [...KNOWN, "put the red screw in the box"] }),
        ),
      },
    });
    await speak(h);
    expect(radios(h)).toHaveLength(3);
    await act(async () => q(h, "marvel0-speech-none")!.click());
    expect(radios(h)).toHaveLength(4);
  });

  test("C: the whole allowed list, nothing chosen, and the hint", async () => {
    const h = await open({ script: { transcribe: echo(matchC()) } });
    await speak(h);
    expect(q(h, "marvel0-speech-proposal")?.getAttribute("data-view")).toBe(
      "list",
    );
    expect(radios(h).map((r) => r.value)).toEqual(KNOWN);
    expect(radios(h).some((r) => r.checked)).toBe(false);
    expect(text(h)).toContain(en["marvel0.speech.c.hint"]);
    expect(button(h.host, "Use this instruction")).toBeUndefined();
  });

  for (const flag of ["stop", "negation", "unsafe"] as const)
    test(`V (${flag}): a banner, the transcript as text, and no candidate to use`, async () => {
      const h = await open({
        script: {
          transcribe: echo(matchV(flag), { transcript: "stop right now" }),
        },
      });
      await speak(h);
      await armed();
      const banner = q(h, "marvel0-speech-flag")!;
      expect(banner.getAttribute("data-flag")).toBe(flag);
      expect(banner.textContent).toContain(
        en[`marvel0.speech.flag.${flag}.title` as keyof typeof en],
      );
      expect(banner.querySelector("[role=alert]")).not.toBeNull();
      expect(radios(h)).toHaveLength(0);
      expect(use(h)).toBeNull();
      expect(button(h.host, /Use/)).toBeUndefined();
      for (const prompt of KNOWN) expect(text(h)).not.toContain(prompt);
      expect(q(h, "marvel0-speech-transcript")?.textContent).toBe(
        "stop right now",
      );
      expect(h.used).toEqual([]);
    });

  test("a stop banner says again that voice does not stop the robot", async () => {
    const h = await open({ script: { transcribe: echo(matchV("stop")) } });
    await speak(h);
    expect(q(h, "marvel0-speech-flag")?.textContent).toContain(
      "Voice cannot stop or pause the robot",
    );
    expect(en["marvel0.speech.flag.stop.body"]).toContain("physical e-stop");
  });

  test("an empty allowed list says so and offers nothing", async () => {
    const h = await open({
      script: { transcribe: echo(matchC({ allowed: [] })) },
    });
    await speak(h);
    expect(radios(h)).toHaveLength(0);
    expect(text(h)).toContain(en["marvel0.speech.empty_list"]);
    await armed();
    expect(use(h)!.disabled).toBe(true);
  });
});

describe("the transcript", () => {
  test("is shown as text, not markup, with invisible and bidi controls removed", async () => {
    const h = await open({
      script: {
        transcribe: echo(matchC(), {
          transcript: "<img src=x onerror=alert(1)> pick‮ the​ plate",
        }),
      },
    });
    await speak(h);
    const heard = q(h, "marvel0-speech-transcript")!;
    expect(heard.querySelector("img")).toBeNull();
    expect(heard.querySelector("bdi")?.textContent).toBe(
      "<img src=x onerror=alert(1)> pick the plate",
    );
    expect(heard.textContent).not.toMatch(/[‮​]/);
  });

  test("can be edited and matched again: the text goes to the match route, never into Use", async () => {
    const h = await open({
      script: {
        transcribe: echo(matchC(), { transcript: "pik the egplant" }),
        match: () => ok(matchedAnswer(matchA(KNOWN[2]))),
      },
    });
    await speak(h);
    await act(async () => button(h.host, "Edit the text")!.click());
    const input = h.host.querySelector<HTMLInputElement>(
      "input[data-speech-draft]",
    )!;
    expect(input.value).toBe("pik the egplant");
    await type(input, "pick the eggplant");
    await act(async () => button(h.host, "Match again")!.click());
    await flushAll();
    expect(h.calls.match).toEqual([
      expect.objectContaining({
        transcript: "pick the eggplant",
        modelId: ALL_MODEL,
      }),
    ]);
    expect(text(h)).toContain(en["marvel0.speech.edited"]);
    expect(q(h, "marvel0-speech-best")?.textContent).toBe(KNOWN[2]);
    await armed();
    await act(async () => use(h)!.click());
    expect(h.used).toEqual([KNOWN[2]]); // the sentence of the list, not the typed text
  });

  test("Enter in the text to match matches again and is cancelled, so no form around it submits", async () => {
    const h = await open({
      script: {
        transcribe: echo(matchC(), { transcript: "pik the egplant" }),
        match: () => ok(matchedAnswer(matchC())),
      },
    });
    await speak(h);
    await act(async () => button(h.host, "Edit the text")!.click());
    const input = h.host.querySelector<HTMLInputElement>(
      "input[data-speech-draft]",
    )!;
    await type(input, "pick");
    const enter = new KeyboardEvent("keydown", {
      key: "Enter",
      bubbles: true,
      cancelable: true,
    });
    await fire(input, enter);
    await flushAll();
    expect(enter.defaultPrevented).toBe(true);
    expect(h.calls.match).toHaveLength(1);
    // and Enter on a radio of the list does not submit either
    const radio = radios(h)[0];
    const onRadio = new KeyboardEvent("keydown", {
      key: "Enter",
      bubbles: true,
      cancelable: true,
    });
    await fire(radio, onRadio);
    expect(onRadio.defaultPrevented).toBe(true);
  });

  test("a failed match says so and drops the proposal", async () => {
    const h = await open({
      script: {
        transcribe: echo(matchC(), { transcript: "pik" }),
        match: () => refused(502, "speech_failed"),
      },
    });
    await speak(h);
    await act(async () => button(h.host, "Edit the text")!.click());
    await act(async () => button(h.host, "Match again")!.click());
    await flushAll();
    // the draft equals the transcript: nothing to match, the editor closes
    expect(h.calls.match).toHaveLength(0);
    expect(h.host.querySelector("input[data-speech-draft]")).toBeNull();
    await act(async () => button(h.host, "Edit the text")!.click());
    const input = h.host.querySelector<HTMLInputElement>(
      "input[data-speech-draft]",
    )!;
    await type(input, "pick");
    await act(async () => button(h.host, "Match again")!.click());
    await flushAll();
    expect(q(h, "marvel0-speech-problem")?.textContent).toContain(
      en["marvel0.err.speech.failed"],
    );
    expect(q(h, "marvel0-speech-proposal")).toBeNull();
  });
});

describe("in Chinese", () => {
  test("the tiers, the differences and the notices use the Chinese catalogue", async () => {
    const h = await open({
      zhLanguage: true,
      script: {
        transcribe: echo(matchB(), {
          language: "Chinese",
          transcript: "把盘子叠起来",
        }),
      },
    });
    await speak(h);
    const view = q(h, "marvel0-speech-proposal")!;
    expect(view.textContent).toContain(zh["marvel0.speech.b.title"]);
    expect(view.textContent).toContain(
      "听到的内容（中文，qwen3-asr-1.7b-hf）：",
    );
    expect(view.textContent).toContain(
      "颜色：你说的是“red”，指令里是“same color”。",
    );
    expect(q(h, "marvel0-speech-transcript")?.getAttribute("lang")).toBe("zh");
    expect(button(h.host, zh["marvel0.speech.btn.use_selected"])).toBeTruthy();
  });
});

describe("leaving", () => {
  test("unmounting aborts what is on its way and ends the capture", async () => {
    const pending = deferred<ReturnType<typeof ok>>();
    const h = await open({ script: { transcribe: () => pending.promise } });
    await speak(h);
    const capture = h.captures.current;
    await act(async () => h.rerender(<div />));
    expect(h.calls.transcribe[0].signal?.aborted).toBe(true);
    expect(capture.disposed).toBe(true);
    pending.resolve(ok(heardAnswer(h.calls.transcribe[0].requestId, matchA())));
    await flushAll(); // nothing is rendered, and nothing throws
  });

  test("the mic control exists exactly once on the card, and nowhere inside a dialog", async () => {
    const h = await open();
    expect(
      h.host.querySelectorAll("[data-testid=marvel0-speech-mic]"),
    ).toHaveLength(1);
    expect(
      h.host.querySelectorAll("button .lucide-mic, button svg").length,
    ).toBeGreaterThan(0);
    expect(
      mic(h).closest("dialog, [role=dialog], [aria-modal=true]"),
    ).toBeNull();
  });

  test("Free the speech model unloads it and reads the state again; it shows only while the model is loaded", async () => {
    const off = await open();
    expect(button(off.host, en["marvel0.speech.btn.release"])).toBeUndefined();
    const h = await open({
      script: { status: ok(statusAnswer({ state: "ready" })) },
    });
    await act(async () =>
      button(h.host, en["marvel0.speech.btn.release"])!.click(),
    );
    await flushAll();
    expect(h.calls.release).toBe(1);
    expect(h.calls.status).toBe(2);
  });
});

describe("freshness at Use", () => {
  for (const tier of ["A", "B"] as const) {
    test(`${tier}: rejecting during Use revokes its delayed response and permits a new choice`, async () => {
      const oldCheck = deferred<ReturnType<typeof ok>>();
      const newCheck = deferred<ReturnType<typeof ok>>();
      let check = 0;
      const h = await open({
        script: {
          transcribe: echo(tier === "A" ? matchA() : matchB()),
          status: () =>
            check === 1
              ? oldCheck.promise
              : check === 2
                ? newCheck.promise
                : ok(statusAnswer()),
        },
      });
      await speak(h);
      await armed();
      if (tier === "B") await act(async () => radios(h)[0].click());
      check = 1;
      await act(async () => use(h)!.click());
      const reject = q(
        h,
        tier === "A" ? "marvel0-speech-not-this" : "marvel0-speech-none",
      ) as HTMLButtonElement;
      expect(reject.disabled).toBe(false);
      await act(async () => reject.click());
      expect(q(h, "marvel0-speech-tier-list")).not.toBeNull();
      expect(
        radios(h).every((radio) => !radio.checked && !radio.disabled),
      ).toBe(true);
      expect(use(h)!.disabled).toBe(true);
      await act(async () => radios(h)[0].click());
      expect(use(h)!.disabled).toBe(false);
      check = 2;
      await act(async () => use(h)!.click());
      oldCheck.resolve(ok(statusAnswer()));
      await flushAll();
      expect(h.used).toEqual([]);
      expect(use(h)!.disabled).toBe(true);
      newCheck.resolve(ok(statusAnswer()));
      await flushAll();
      expect(h.used).toEqual([KNOWN[0]]);
    });
  }

  test("a changed allowed revision in the same model expires without filling", async () => {
    let revision = "test-revision";
    const h = await open({
      script: {
        status: () => ok(statusAnswer({ allowed_revision: revision })),
      },
    });
    await speak(h);
    await armed();
    revision = "changed-revision";
    await act(async () => use(h)!.click());
    await flushAll();
    expect(h.used).toEqual([]);
    expect(use(h)).toBeNull();
    expect(text(h)).toContain(en["marvel0.speech.expired"]);
  });

  test("a gate that closes after the proposal cannot fill the form", async () => {
    let allowed = true;
    const h = await open({
      script: {
        status: () =>
          ok(
            statusAnswer({
              gate: { allowed, reasons: allowed ? [] : ["policy_starting"] },
            }),
          ),
      },
    });
    await speak(h);
    await armed();
    allowed = false;
    await act(async () => use(h)!.click());
    await flushAll();
    expect(h.used).toEqual([]);
    expect(mic(h).disabled).toBe(true);
  });

  test("a formerly closed gate refreshes while the page stays visible", async () => {
    let allowed = false;
    const h = await open({
      script: {
        status: () =>
          ok(
            statusAnswer({
              gate: { allowed, reasons: allowed ? [] : ["policy_starting"] },
            }),
          ),
      },
    });
    expect(mic(h).disabled).toBe(true);
    allowed = true;
    await advance(30_000);
    await flushAll();
    expect(mic(h).disabled).toBe(false);
    expect(h.audio.getUserMediaCalls).toBe(0);
    expect(h.calls.transcribe).toEqual([]);
  });

  test("Use revalidation is single-flight and a pending check cannot start a mic", async () => {
    const pending = deferred<ReturnType<typeof ok>>();
    let verify = false;
    const h = await open({
      script: { status: () => (verify ? pending.promise : ok(statusAnswer())) },
    });
    await speak(h);
    await armed();
    verify = true;
    const before = h.calls.status;
    await act(async () => {
      use(h)!.click();
      use(h)!.click();
    });
    expect(h.calls.status).toBe(before + 1);
    expect(mic(h).disabled).toBe(true);
    const starts = h.captures.current.starts;
    await pointer(mic(h), "pointerdown");
    expect(h.captures.current.starts).toBe(starts);
    pending.resolve(ok(statusAnswer()));
    await flushAll();
    expect(h.used).toEqual([KNOWN[2]]);
  });

  test("IME Enter commits input without matching or submitting", async () => {
    const h = await open();
    await speak(h);
    await act(async () =>
      button(h.host, en["marvel0.speech.btn.edit"])!.click(),
    );
    const input = h.host.querySelector<HTMLInputElement>(
      "input[data-speech-draft=true]",
    )!;
    expect(input).not.toBeNull();
    const event = new KeyboardEvent("keydown", {
      key: "Enter",
      isComposing: true,
      bubbles: true,
      cancelable: true,
    });
    await fire(input, event);
    expect(h.calls.match).toEqual([]);
    expect(event.defaultPrevented).toBe(false);
  });
});

test("the existing live region announces when a proposal arrives", async () => {
  const h = await open();
  const live = q(h, "marvel0-speech-status")!;
  expect(live.getAttribute("role")).toBe("status");
  expect(live.textContent).toBe("");
  await speak(h);
  expect(q(h, "marvel0-speech-status")).toBe(live);
  expect(live.textContent).toBe(en["marvel0.speech.review_ready"]);
});

describe("the generated sentence", () => {
  const useGenerated = (h: H) =>
    q(h, "marvel0-speech-use-generated") as HTMLButtonElement | null;
  const useOriginal = (h: H) =>
    q(h, "marvel0-speech-use-original") as HTMLButtonElement | null;

  test("is shown above the matched instructions, labelled as generated, and Use hands it over", async () => {
    const h = await open({
      script: { transcribe: echo(matchC({ generated: generated() })) },
    });
    await speak(h);
    const block = q(h, "marvel0-speech-generated")!;
    expect(block).not.toBeNull();
    expect(q(h, "marvel0-speech-generated-prompt")?.textContent).toBe(
      "pick eggplant into blue bowl",
    );
    expect(block.textContent).toContain(en["marvel0.speech.generated.title"]);
    expect(block.textContent).toContain("pick {A} into {B}");
    expect(block.textContent).toContain("117");
    // above the list of the allowed instructions
    const list = q(h, "marvel0-speech-tier-list")!;
    expect(
      block.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(useGenerated(h)!.disabled).toBe(true);
    await armed();
    await act(async () => useGenerated(h)!.click());
    await flushAll();
    expect(h.used).toEqual(["pick eggplant into blue bowl"]);
  });

  test("offers the dataset sentence with the same meaning beside it", async () => {
    const h = await open({
      script: { transcribe: echo(matchC({ generated: generated() })) },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-generated-original")?.textContent).toBe(
      "put eggplant into blue bowl",
    );
    await armed();
    await act(async () => useOriginal(h)!.click());
    await flushAll();
    expect(h.used).toEqual(["put eggplant into blue bowl"]);
  });

  test("names the words that came from outside the object list", async () => {
    const h = await open({
      script: {
        transcribe: echo(
          matchC({
            generated: generated({
              prompt: "pick zucchini on pink plate",
              dataset_original: null,
              slots: [
                { said: "zucchini", english: "zucchini", source: "english" },
                { said: "plate", english: "plate", source: "lexicon" },
              ],
            }),
          }),
        ),
      },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-generated-slots")?.textContent).toContain(
      "zucchini",
    );
    expect(useOriginal(h)).toBeNull();
  });

  test("a flagged result shows no generated sentence even if the answer carries one", async () => {
    const h = await open({
      script: {
        transcribe: echo(matchV("negation", { generated: generated() })),
      },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-generated")).toBeNull();
    expect(useGenerated(h)).toBeNull();
    expect(h.used).toEqual([]);
  });

  test("the restricted family gets no generated sentence even if the answer carries one", async () => {
    const h = await open({
      modelId: SP_MODEL,
      script: {
        transcribe: echo(
          matchC({
            family: "restricted",
            allowed: RESTRICTED,
            generated: generated(),
          }),
        ),
      },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-generated")).toBeNull();
    expect(q(h, "marvel0-speech-generated-none")).toBeNull();
  });

  test("says why there is none, with the names that need English", async () => {
    const h = await open({
      script: {
        transcribe: echo(
          matchC({
            generated: generated({
              status: "untranslated",
              prompt: null,
              dataset_original: null,
              untranslated: ["榴莲"],
            }),
          }),
        ),
      },
    });
    await speak(h);
    const none = q(h, "marvel0-speech-generated-none")!;
    expect(none.textContent).toContain("榴莲");
    expect(useGenerated(h)).toBeNull();
  });

  test("a translated name is shown with its back-translation", async () => {
    const h = await open({
      script: {
        transcribe: echo(
          matchC({
            generated: generated({
              prompt: "pick kumquat into blue bowl",
              dataset_original: null,
              slots: [
                { said: "金桔", english: "kumquat", source: "translation" },
                { said: "碗", english: "bowl", source: "lexicon" },
              ],
              translations: [translation()],
            }),
          }),
        ),
      },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-generated-translated")?.textContent).toContain(
      "金桔 → kumquat (→ 金桔)",
    );
    expect(q(h, "marvel0-speech-generated-slots")).toBeNull();
    expect(useGenerated(h)).not.toBeNull();
  });

  test("says what the model answered for a name it could not use", async () => {
    const h = await open({
      script: {
        transcribe: echo(
          matchC({
            generated: generated({
              status: "untranslated",
              prompt: null,
              dataset_original: null,
              untranslated: ["卷笔刀", "皮球"],
              translations: [
                translation({
                  said: "卷笔刀",
                  english: "eraser",
                  back: "橡皮擦",
                  check: null,
                  ok: false,
                  reason: "unchecked",
                }),
                translation({
                  said: "皮球",
                  english: "ball",
                  back: null,
                  check: null,
                  ok: false,
                  reason: "known_as",
                  known_as: ["球", "小球"],
                }),
              ],
            }),
          }),
        ),
      },
    });
    await speak(h);
    const list = q(h, "marvel0-speech-generated-refused")!;
    expect(list.textContent).toContain("eraser");
    expect(list.textContent).toContain("橡皮擦");
    expect(list.textContent).toContain("球, 小球");
    expect(
      list.querySelector('[data-refusal="known_as"]')?.textContent,
    ).toContain("ball");
    expect(q(h, "marvel0-speech-generated-not-asked")).toBeNull();
    expect(useGenerated(h)).toBeNull();
  });

  test("after a failed sentence, a passed translation and a missing back-translation are shown", async () => {
    const h = await open({
      script: {
        transcribe: echo(
          matchC({
            generated: generated({
              status: "no_task",
              prompt: null,
              dataset_original: null,
              translations: [
                translation(),
                translation({
                  said: "榴莲",
                  english: "durian",
                  back: null,
                  check: null,
                  ok: false,
                  reason: "unchecked",
                }),
              ],
            }),
          }),
        ),
      },
    });
    await speak(h);
    const list = q(h, "marvel0-speech-generated-refused")!;
    expect(list.querySelector('[data-refusal="none"]')?.textContent).toContain(
      "kumquat",
    );
    expect(
      list.querySelector('[data-refusal="unchecked"]')?.textContent,
    ).not.toContain("“”");
    expect(useGenerated(h)).toBeNull();
  });

  test("says why the names were not translated at all", async () => {
    const h = await open({
      script: {
        transcribe: echo(
          matchC({
            generated: generated({
              status: "untranslated",
              prompt: null,
              dataset_original: null,
              untranslated: ["榴莲"],
              untranslated_why: "not_loaded",
            }),
          }),
        ),
      },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-generated-not-asked")?.textContent).toContain(
      en["marvel0.speech.generated.not_asked.not_loaded"],
    );
  });

  test("a guessed word is shown as a guess, not as a word outside the list", async () => {
    const h = await open({
      script: {
        transcribe: echo(
          matchC({
            generated: generated({
              prompt: "pick pear into bowl",
              dataset_original: null,
              slots: [
                { said: "pearl", english: "pear", source: "repair" },
                { said: "bowl", english: "bowl", source: "lexicon" },
              ],
              repairs: [{ heard: "pearl", as: "pear" }],
            }),
          }),
        ),
      },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-generated-repairs")?.textContent).toContain(
      "pearl → pear",
    );
    expect(q(h, "marvel0-speech-generated-slots")).toBeNull();
  });

  test("an unclear result says why and offers nothing", async () => {
    const h = await open({
      script: {
        transcribe: echo(
          matchC({
            generated: generated({
              status: "unclear",
              prompt: null,
              dataset_original: null,
            }),
          }),
        ),
      },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-generated-none")?.textContent).toBe(
      en["marvel0.speech.generated.why.unclear"],
    );
    expect(useGenerated(h)).toBeNull();
  });

  test("an answer without the generated block works as before", async () => {
    const h = await open({ script: { transcribe: echo(matchA(KNOWN[2])) } });
    await speak(h);
    expect(q(h, "marvel0-speech-generated")).toBeNull();
    expect(q(h, "marvel0-speech-generated-none")).toBeNull();
    await armed();
    await act(async () => use(h)!.click());
    expect(h.used).toEqual([KNOWN[2]]);
  });
});

describe("the sentence as heard", () => {
  const block = (h: H) => q(h, "marvel0-speech-asheard");
  const useHeard = (h: H) =>
    q(h, "marvel0-speech-use-asheard") as HTMLButtonElement | null;
  const said = (match: Record<string, unknown>, over = {}) =>
    echo(match, { transcript: TENNIS_SAID, ...over });

  test("is offered first when generation and matching both failed, and Use fills the tidy sentence", async () => {
    const h = await open({ script: { transcribe: said(matchNothing()) } });
    await speak(h);
    expect(q(h, "marvel0-speech-transcript")?.textContent).toBe(TENNIS_SAID);
    expect(q(h, "marvel0-speech-generated-none")).not.toBeNull();
    expect(q(h, "marvel0-speech-asheard-prompt")?.textContent).toBe(TENNIS);
    expect(block(h)?.textContent).toContain(en["marvel0.speech.asheard.title"]);
    expect(useHeard(h)?.textContent).toBe(en["marvel0.speech.btn.use_asheard"]);
    // above the generation's reason and the list of the allowed instructions
    for (const later of [
      "marvel0-speech-generated-none",
      "marvel0-speech-tier-list",
    ])
      expect(
        block(h)!.compareDocumentPosition(q(h, later)!) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
    // alone, it is the main button; it waits for the 800 ms like any Use
    expect(useHeard(h)!.disabled).toBe(true);
    await armed();
    expect(useHeard(h)!.disabled).toBe(false);
    await act(async () => useHeard(h)!.click());
    await flushAll();
    expect(h.used).toEqual([TENNIS]);
    expect(q(h, "marvel0-speech-notice")?.getAttribute("data-kind")).toBe(
      "used",
    );
  });

  test("is an extra option when a sentence was generated or matched: the default stays what it was", async () => {
    const h = await open({
      script: {
        transcribe: said(
          matchA(KNOWN[2], {
            generated: generated(),
            as_heard: asHeard(TENNIS),
          }),
        ),
      },
    });
    await speak(h);
    // the matched instruction is still the preselected, primary answer
    expect(q(h, "marvel0-speech-best")?.textContent).toBe(KNOWN[2]);
    expect(q(h, "marvel0-speech-generated-prompt")?.textContent).toBe(
      "pick eggplant into blue bowl",
    );
    expect(
      block(h)!.compareDocumentPosition(q(h, "marvel0-speech-generated")!) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    await armed();
    await act(async () => use(h)!.click());
    await flushAll();
    expect(h.used).toEqual([KNOWN[2]]);
  });

  test("is there for a tier-B result and after Not this one, beside the list", async () => {
    const h = await open({
      script: { transcribe: said(matchB({ as_heard: asHeard(TENNIS) })) },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-tier-b")).not.toBeNull();
    expect(useHeard(h)).not.toBeNull();
    await armed();
    await act(async () => q(h, "marvel0-speech-none")!.click());
    await flushAll();
    expect(q(h, "marvel0-speech-tier-list")).not.toBeNull();
    expect(useHeard(h)!.disabled).toBe(false);
  });

  test("an edited text gets its own sentence as heard", async () => {
    const h = await open({
      script: {
        transcribe: said(matchNothing()),
        match: ok(
          matchedAnswer(
            matchC({
              as_heard: asHeard("stack the plates"),
              generated: generated({ status: "unclear", prompt: null }),
            }),
          ),
        ),
      },
    });
    await speak(h);
    await act(async () =>
      Array.from(h.host.querySelectorAll("button"))
        .find((b) => b.textContent === en["marvel0.speech.btn.edit"])!
        .click(),
    );
    await type(
      h.host.querySelector("input[data-speech-draft]") as HTMLInputElement,
      "Stack the Plates.",
    );
    await act(async () =>
      Array.from(h.host.querySelectorAll("button"))
        .find((b) => b.textContent === en["marvel0.speech.btn.match_again"])!
        .click(),
    );
    await flushAll();
    expect(h.calls.match.map((c) => c.transcript)).toEqual([
      "Stack the Plates.",
    ]);
    expect(q(h, "marvel0-speech-asheard-prompt")?.textContent).toBe(
      "stack the plates",
    );
    await armed();
    await act(async () => useHeard(h)!.click());
    await flushAll();
    expect(h.used).toEqual(["stack the plates"]);
  });

  test("is disabled for a restricted model, with the reason, even if the server found no fault", async () => {
    const h = await open({
      modelId: SP_MODEL,
      script: {
        transcribe: said(
          matchNothing({ family: "restricted", allowed: RESTRICTED }),
        ),
      },
    });
    await speak(h);
    await armed();
    expect(block(h)).not.toBeNull();
    expect(useHeard(h)!.disabled).toBe(true);
    expect(q(h, "marvel0-speech-asheard-why")?.textContent).toBe(
      en["marvel0.speech.family.restricted"],
    );
    await act(async () => useHeard(h)!.click());
    await flushAll();
    expect(h.used).toEqual([]);
  });

  test("is disabled with the field's own reason when the task instruction would be refused", async () => {
    const h = await open({
      script: {
        transcribe: said(
          matchNothing({
            as_heard: asHeard("pick the cup's lid", "forbidden_char"),
          }),
        ),
      },
    });
    await speak(h);
    await armed();
    expect(q(h, "marvel0-speech-asheard-prompt")?.textContent).toBe(
      "pick the cup's lid",
    );
    expect(useHeard(h)!.disabled).toBe(true);
    expect(q(h, "marvel0-speech-asheard-why")?.textContent).toBe(
      en["marvel0.err.prompt.forbidden_char"]
        .replace("{n}", "300")
        .replace("{chars}", "' \" \\ $ ` !"),
    );
    await act(async () => useHeard(h)!.click());
    await flushAll();
    expect(h.used).toEqual([]);
  });

  test("a Chinese sentence is offered as it is, with the warning that the policy was trained on English", async () => {
    const h = await open({
      script: {
        transcribe: echo(
          matchNothing({ as_heard: asHeard("把网球放进绿色盘子") }),
          {
            transcript: "把网球放进绿色盘子。",
            language: "Chinese",
          },
        ),
      },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-asheard-prompt")?.textContent).toBe(
      "把网球放进绿色盘子",
    );
    expect(q(h, "marvel0-speech-asheard-chinese")?.textContent).toBe(
      en["marvel0.speech.asheard.chinese"],
    );
    await armed();
    await act(async () => useHeard(h)!.click());
    await flushAll();
    expect(h.used).toEqual(["把网球放进绿色盘子"]);
  });

  test("an English sentence has no such warning", async () => {
    const h = await open({ script: { transcribe: said(matchNothing()) } });
    await speak(h);
    expect(q(h, "marvel0-speech-asheard-chinese")).toBeNull();
    expect(q(h, "marvel0-speech-asheard-no-auto")).toBeNull();
  });

  test("a flagged result offers nothing, this included", async () => {
    const h = await open({
      script: {
        transcribe: said(matchV("stop", { as_heard: asHeard(TENNIS) })),
      },
    });
    await speak(h);
    expect(block(h)).toBeNull();
    expect(useHeard(h)).toBeNull();
  });

  test("an answer without it (an older server) shows no such option", async () => {
    const h = await open({ script: { transcribe: said(matchC()) } });
    await speak(h);
    expect(block(h)).toBeNull();
  });

  test("a model switch shows the new model's verdict on the same words", async () => {
    const h = await open({
      script: {
        transcribe: said(matchNothing()),
        match: ok(
          matchedAnswer(
            matchNothing({
              family: "restricted",
              allowed: RESTRICTED,
              as_heard: asHeard(TENNIS, "unknown_for_model"),
            }),
          ),
        ),
      },
    });
    await speak(h);
    await armed();
    expect(useHeard(h)!.disabled).toBe(false);
    await h.setModel(SP_MODEL);
    expect(h.calls.match.map((c) => c.modelId)).toEqual([SP_MODEL]);
    expect(useHeard(h)!.disabled).toBe(true);
    expect(q(h, "marvel0-speech-asheard-why")?.textContent).toBe(
      en["marvel0.speech.family.restricted"],
    );
  });

  test("in Chinese the option and its button are in Chinese", async () => {
    const h = await open({
      zhLanguage: true,
      script: { transcribe: said(matchNothing()) },
    });
    await speak(h);
    expect(block(h)?.textContent).toContain(zh["marvel0.speech.asheard.title"]);
    expect(useHeard(h)?.textContent).toBe(zh["marvel0.speech.btn.use_asheard"]);
  });
});

describe("the sentence as heard in the voice run", () => {
  const RUNNING: VoiceRun = {
    on: true,
    armedAt: 1,
    status: null,
    arm: () => undefined,
    disarm: () => undefined,
    submit: async () => undefined,
  };
  const useHeard = (h: H) =>
    q(h, "marvel0-speech-use-asheard") as HTMLButtonElement | null;

  test("never starts by itself, however long the countdown: it says so and waits for a press", async () => {
    const h = await open({
      voiceRun: RUNNING,
      script: {
        transcribe: echo(matchNothing(), { transcript: TENNIS_SAID }),
      },
    });
    await speak(h);
    await advance(5_000);
    await advance(5_000);
    await advance(5_000);
    expect(h.used).toEqual([]);
    expect(q(h, "marvel0-speech-run-no-auto")?.getAttribute("data-why")).toBe(
      "choose",
    );
    expect(q(h, "marvel0-speech-run-auto")).toBeNull();
    expect(q(h, "marvel0-speech-asheard-no-auto")?.textContent).toBe(
      en["marvel0.speech.asheard.no_auto"],
    );
    expect(useHeard(h)?.textContent).toBe(en["marvel0.speech.btn.run_asheard"]);
    // a press runs it
    await act(async () => useHeard(h)!.click());
    await flushAll();
    expect(h.used).toEqual([TENNIS]);
  });

  test("the generated sentence beside it still runs by itself, and only that one", async () => {
    const h = await open({
      voiceRun: RUNNING,
      script: {
        transcribe: echo(
          matchC({ generated: generated(), as_heard: asHeard(TENNIS) }),
          { transcript: TENNIS_SAID },
        ),
      },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-run-auto")).not.toBeNull();
    expect(useHeard(h)!.disabled).toBe(true);
    await advance(2_100);
    await flushAll();
    expect(h.used).toEqual(["put eggplant into blue bowl"]);
  });

  test("a tier-A instruction beside it still runs by itself", async () => {
    const h = await open({
      voiceRun: RUNNING,
      script: {
        transcribe: echo(matchA(KNOWN[1], { as_heard: asHeard(TENNIS) }), {
          transcript: TENNIS_SAID,
        }),
      },
    });
    await speak(h);
    await advance(2_100);
    await flushAll();
    expect(h.used).toEqual([KNOWN[1]]);
  });

  test("with the voice run off the card does not mention the countdown", async () => {
    const h = await open({
      script: { transcribe: echo(matchNothing(), { transcript: TENNIS_SAID }) },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-asheard-no-auto")).toBeNull();
    expect(useHeard(h)?.textContent).toBe(en["marvel0.speech.btn.use_asheard"]);
  });
});

describe("where the time went", () => {
  const timing = (h: H) => q(h, "marvel0-speech-timing");
  /** An answer that takes `ms` of the fake clock, with the server's numbers. */
  const slow =
    (ms: number, server: Record<string, number>, match = matchA()) =>
    (call: { requestId: string }) => {
      clock.advance(ms);
      return ok(heardAnswer(call.requestId, match, { timing_ms: server }));
    };

  test("is one muted line under the answer, with the load left out when it is 0", async () => {
    const h = await open({
      script: {
        transcribe: slow(2300, {
          load: 0,
          infer: 900,
          match: 100,
          total: 1700,
        }),
      },
    });
    await speak(h);
    expect(timing(h)?.textContent).toBe(
      "Took 2.3 s: transcription 0.9 s, matching 0.1 s, rest (upload, page) 0.6 s",
    );
    expect(timing(h)?.className).toContain("rg-muted");
  });

  test("says the model load when there was one, in the page's language", async () => {
    const h = await open({
      zhLanguage: true,
      script: {
        transcribe: slow(4800, {
          load: 3100,
          infer: 900,
          match: 100,
          total: 4100,
        }),
      },
    });
    await speak(h);
    expect(timing(h)?.textContent).toBe(
      "用时 4.8 s：加载模型 3.1 s，转写 0.9 s，匹配 0.1 s，其余（上传、页面）0.7 s",
    );
  });

  test("counts from the release of the button, not from the press", async () => {
    const h = await open({
      script: { transcribe: slow(1000, { load: 0, infer: 400, total: 600 }) },
    });
    await speak(h, 3000);
    expect(timing(h)?.textContent).toContain("Took 1.0 s");
  });

  test("an answer that lacks the server's numbers still says how long the wait was", async () => {
    const h = await open({
      script: {
        transcribe: (call: { requestId: string }) => {
          clock.advance(2000);
          return ok(
            heardAnswer(call.requestId, matchA(), { timing_ms: undefined }),
          );
        },
      },
    });
    await speak(h);
    expect(timing(h)?.textContent).toBe("Took 2.0 s");
  });

  test("is shown for a recording nobody could read too, and goes with a new press", async () => {
    const h = await open({
      script: {
        transcribe: (call: { requestId: string }) => {
          clock.advance(1500);
          return ok(
            heardAnswer(call.requestId, null, {
              heard: false,
              reason: "no_speech",
              transcript: "",
              language: null,
              timing_ms: { load: 0, infer: 800, match: 0, total: 1000 },
            }),
          );
        },
      },
    });
    await speak(h);
    expect(timing(h)?.textContent).toBe(
      "Took 1.5 s: transcription 0.8 s, rest (upload, page) 0.5 s",
    );
    await pointer(mic(h), "pointerdown");
    expect(timing(h)).toBeNull();
  });

  test("an answer to edited text says how long matching took", async () => {
    const h = await open({
      script: {
        transcribe: echo(matchA()),
        match: () => {
          clock.advance(400);
          return {
            ...ok(matchedAnswer(matchC())),
            data: {
              ...matchedAnswer(matchC()),
              timing_ms: { match: 150, total: 150 },
            },
          };
        },
      },
    });
    await speak(h);
    await act(async () =>
      Array.from(h.host.querySelectorAll("button"))
        .find((b) => b.textContent === en["marvel0.speech.btn.edit"])!
        .click(),
    );
    await type(
      h.host.querySelector("input[data-speech-draft]") as HTMLInputElement,
      "stack the plates",
    );
    await act(async () =>
      Array.from(h.host.querySelectorAll("button"))
        .find((b) => b.textContent === en["marvel0.speech.btn.match_again"])!
        .click(),
    );
    await flushAll();
    expect(timing(h)?.textContent).toBe(
      "Took 0.4 s: matching 0.2 s, rest (upload, page) 0.3 s",
    );
  });
});

describe("the task set preview", () => {
  const stepUse = (h: H) =>
    Array.from(
      h.host.querySelectorAll<HTMLButtonElement>(
        "[data-testid=marvel0-speech-step-use]",
      ),
    );
  const steps = (h: H) =>
    Array.from(
      h.host.querySelectorAll<HTMLElement>("[data-testid=marvel0-speech-step]"),
    );
  const twoSteps = (over: Record<string, unknown> = {}) =>
    matchC({
      task_set: taskSetOf(
        [taskStep(1, [KNOWN[2]]), taskStep(2, [KNOWN[1]])],
        over,
      ),
    });

  test("shows the steps in order with the allowed sentence of each, a grade, and says nothing runs", async () => {
    const h = await open({ script: { transcribe: echo(twoSteps()) } });
    await speak(h);
    const set = q(h, "marvel0-speech-set")!;
    expect(set).not.toBeNull();
    expect(set.textContent).toContain(en["marvel0.speech.set.title"]);
    expect(steps(h)).toHaveLength(2);
    expect(steps(h)[0]!.textContent).toContain("Step 1");
    expect(steps(h)[0]!.textContent).toContain(KNOWN[2]);
    expect(steps(h)[0]!.textContent).toContain("Grade A");
    expect(steps(h)[1]!.textContent).toContain("Step 2");
    expect(steps(h)[1]!.textContent).toContain(KNOWN[1]);
    expect(steps(h)[0]!.textContent).toContain("step 1 words");
    const note = q(h, "marvel0-speech-set-note")!.textContent!;
    expect(note).toContain("Nothing runs");
    expect(note).toContain("nothing is sent to a client or the arm");
    expect(note).toContain("2 steps");
    expect(h.host.querySelector("ol")).not.toBeNull();
  });

  test("Use on a step hands over that one allowed sentence, after the delay, once", async () => {
    const h = await open({ script: { transcribe: echo(twoSteps()) } });
    await speak(h);
    expect(stepUse(h)).toHaveLength(2);
    expect(stepUse(h).every((button) => button.disabled)).toBe(true);
    await act(async () => stepUse(h)[1]!.click());
    expect(h.used).toEqual([]);
    await armed();
    expect(stepUse(h).every((button) => !button.disabled)).toBe(true);
    await act(async () => stepUse(h)[1]!.click());
    await flushAll();
    expect(h.used).toEqual([KNOWN[1]]);
    expect(q(h, "marvel0-speech-set")).toBeNull();
    expect(q(h, "marvel0-speech-notice")!.getAttribute("data-kind")).toBe(
      "used",
    );
    // nothing but the one status check was asked of the server
    expect(h.calls.match).toHaveLength(0);
    expect(h.calls.transcribe).toHaveLength(1);
  });

  test("a grade B step offers up to three sentences with no favourite; a grade C step offers none", async () => {
    const answer = matchC({
      task_set: taskSetOf([
        taskStep(1, [KNOWN[1], KNOWN[0], KNOWN[2]], { tier: "B" }),
        taskStep(2, [], { tier: "C" }),
        taskStep(3, [KNOWN[2]]),
      ]),
    });
    const h = await open({ script: { transcribe: echo(answer) } });
    await speak(h);
    await armed();
    expect(steps(h).map((step) => step.getAttribute("data-tier"))).toEqual([
      "B",
      "C",
      "A",
    ]);
    expect(steps(h)[0]!.textContent).toContain(en["marvel0.speech.set.choose"]);
    expect(steps(h)[1]!.textContent).toContain(en["marvel0.speech.set.none"]);
    expect(stepUse(h)).toHaveLength(4); // 3 + 0 + 1
    expect(steps(h)[1]!.querySelector("button")).toBeNull();
    // choosing is an act: nothing is checked, selected or used by itself
    expect(h.used).toEqual([]);
    await act(async () => stepUse(h)[1]!.click());
    await flushAll();
    expect(h.used).toEqual([KNOWN[0]]);
  });

  test("tells the person when the order was taken from their numbers", async () => {
    const h = await open({
      script: { transcribe: echo(twoSteps({ reordered: true })) },
    });
    await speak(h);
    expect(text(h)).toContain(en["marvel0.speech.set.reordered"]);
    expect(text(h)).not.toContain(en["marvel0.speech.set.uncertain"]);
  });

  test("asks the person to check an order that could not be read", async () => {
    const h = await open({
      script: { transcribe: echo(twoSteps({ order_uncertain: true })) },
    });
    await speak(h);
    expect(text(h)).toContain(en["marvel0.speech.set.uncertain"]);
    expect(text(h)).not.toContain(en["marvel0.speech.set.reordered"]);
  });

  test("names the steps that were not understood and asks for a check", async () => {
    const h = await open({
      script: { transcribe: echo(twoSteps({ unclear: [2] })) },
    });
    await speak(h);
    expect(text(h)).toContain(
      "Not fully understood: step 2. Check what was heard before you use any step.",
    );
  });

  test("says nothing of the kind when every step was understood", async () => {
    const h = await open({ script: { transcribe: echo(twoSteps()) } });
    await speak(h);
    expect(text(h)).not.toContain("Not fully understood");
  });

  test("steps shown as one say so", async () => {
    const answer = matchC({
      task_set: taskSetOf(
        [
          taskStep(1, [KNOWN[0]], { spoken: [1, 2] }),
          taskStep(2, [KNOWN[2]], { spoken: [3] }),
        ],
        { spoken_steps: 3 },
      ),
    });
    const h = await open({ script: { transcribe: echo(answer) } });
    await speak(h);
    expect(steps(h)[0]!.textContent).toContain(
      "Your steps 1, 2 are shown as one",
    );
    expect(steps(h)[1]!.textContent).not.toContain("shown as one");
  });

  const hidden: Array<[string, () => Record<string, unknown>]> = [
    [
      "one step",
      () => matchC({ task_set: taskSetOf([taskStep(1, [KNOWN[2]])]) }),
    ],
    ["an answer without a set", () => matchC()],
    [
      "a stop beside the set",
      () =>
        matchV("stop", {
          task_set: taskSetOf([
            taskStep(1, [KNOWN[2]]),
            taskStep(2, [KNOWN[1]]),
          ]),
        }),
    ],
    ["a refused set", () => twoSteps({ refused: "stop" })],
    [
      "a step that is not an allowed sentence",
      () =>
        matchC({
          task_set: taskSetOf([
            taskStep(1, [KNOWN[2]]),
            taskStep(2, ["rm -rf /"]),
          ]),
        }),
    ],
  ];
  for (const [name, answer] of hidden) {
    test(`is not shown for ${name}`, async () => {
      const h = await open({ script: { transcribe: echo(answer()) } });
      await speak(h);
      expect(q(h, "marvel0-speech-proposal")).not.toBeNull();
      expect(q(h, "marvel0-speech-set")).toBeNull();
      expect(stepUse(h)).toHaveLength(0);
      expect(text(h)).not.toContain("rm -rf");
    });
  }

  test("said steps are shown as text only (a transcript cannot change the page around it)", async () => {
    const hostile = "</li><b>x</b> \u202e abc";
    const answer = matchC({
      task_set: taskSetOf([
        taskStep(1, [KNOWN[2]], { heard: hostile }),
        taskStep(2, [KNOWN[1]]),
      ]),
    });
    const h = await open({ script: { transcribe: echo(answer) } });
    await speak(h);
    expect(steps(h)).toHaveLength(2);
    expect(h.host.querySelector("b")).toBeNull();
    expect(steps(h)[0]!.textContent).not.toContain("\u202e");
  });

  test("a set with more steps than can be shown says so and shows none", async () => {
    const h = await open({
      script: {
        transcribe: echo(
          matchC({
            task_set: taskSetOf([], { too_many: true, spoken_steps: 13 }),
          }),
        ),
      },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-set")).toBeNull();
    expect(q(h, "marvel0-speech-set-too-many")!.textContent).toContain("12");
  });

  test("a model switch keeps no step: the proposal is matched again for the new model", async () => {
    const h = await open({
      script: {
        transcribe: echo(twoSteps()),
        match: ok(matchedAnswer(matchC())),
      },
    });
    await speak(h);
    expect(stepUse(h)).toHaveLength(2);
    await h.setModel(SP_MODEL);
    await flushAll();
    expect(stepUse(h)).toHaveLength(0);
  });

  test("speaks Chinese, with the same rules", async () => {
    const h = await open({
      zhLanguage: true,
      script: { transcribe: echo(twoSteps(), { language: "Chinese" }) },
    });
    await speak(h);
    expect(q(h, "marvel0-speech-set")!.textContent).toContain(
      zh["marvel0.speech.set.title"],
    );
    expect(steps(h)[1]!.textContent).toContain("第 2 步");
    expect(q(h, "marvel0-speech-set-note")!.textContent).toContain(
      "没有任何东西在执行",
    );
    await armed();
    await act(async () => stepUse(h)[0]!.click());
    await flushAll();
    expect(h.used).toEqual([KNOWN[2]]);
  });
});
