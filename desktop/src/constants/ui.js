export const DOMAIN_ORDER = [
  ["overview", "Overview"],
  ["assistant", "Assistant"],
  ["automation", "Automation"],
  ["event_bus", "Event Bus"],
  ["persona", "Persona Engine"],
  ["memory", "Memory"],
  ["procedures", "Procedures"],
  ["logs", "Logs"],
  ["voice", "Voice"],
];

export const TRAIT_GROUPS = {
  Personality: ["openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism"],
  "Behavioral Modifiers": ["verbosity", "tone", "risk_tolerance"],
};

export const DEFAULT_PERSONA_VALUES = {
  openness: 0.5,
  conscientiousness: 0.5,
  extraversion: 0.5,
  agreeableness: 0.5,
  neuroticism: 0.5,
  verbosity: 0.5,
  tone: 0.5,
  risk_tolerance: 0.5,
};

export const VOICE_MODELS = ["base.en", "small.en", "medium.en", "large-v3"];

export const DEFAULT_ONBOARDING_PROFILE = {
  name: "",
  goals: "",
  routine: "",
  focus: "",
  tone: "friendly",
};

export const PREFERRED_TONE_OPTIONS = [
  { value: "formal", label: "Formal" },
  { value: "friendly", label: "Friendly" },
  { value: "concise", label: "Concise" },
  { value: "encouraging", label: "Encouraging" },
  { value: "strategic", label: "Strategic" },
];
