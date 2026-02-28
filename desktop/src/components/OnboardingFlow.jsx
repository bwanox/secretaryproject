import { useEffect, useState } from "react";
import { DEFAULT_ONBOARDING_PROFILE, PREFERRED_TONE_OPTIONS } from "../constants/ui.js";

const ONBOARDING_STEPS = [
  {
    key: "name",
    title: "What should I call you?",
    hint: "Your preferred name helps me personalize every response.",
    placeholder: "e.g., Bilal",
  },
  {
    key: "goals",
    title: "What are your current goals?",
    hint: "Share your short-term and long-term goals.",
    placeholder: "e.g., Ship my SaaS MVP, improve focus, and workout 4x/week.",
  },
  {
    key: "routine",
    title: "What does your daily routine look like?",
    hint: "I can give better timing and planning suggestions with this context.",
    placeholder: "e.g., Deep work in mornings, meetings after lunch, gym in evenings.",
  },
  {
    key: "focus",
    title: "What is your main work or study focus?",
    hint: "This helps me prioritize relevant advice and automation.",
    placeholder: "e.g., Full-stack product development and client delivery.",
  },
  {
    key: "tone",
    title: "What response style do you prefer?",
    hint: "Choose the tone you want me to default to.",
    placeholder: "",
  },
];

function normalizeProfile(rawProfile) {
  return {
    name: String(rawProfile?.name || "").trim(),
    goals: String(rawProfile?.goals || "").trim(),
    routine: String(rawProfile?.routine || "").trim(),
    focus: String(rawProfile?.focus || "").trim(),
    tone: String(rawProfile?.tone || "friendly").trim().toLowerCase() || "friendly",
  };
}

function isFilled(value) {
  return String(value || "").trim().length > 0;
}

function OnboardingFlow({ open, completed, busy, status, profile, onSave, onClose }) {
  const [stepIndex, setStepIndex] = useState(0);
  const [draft, setDraft] = useState(DEFAULT_ONBOARDING_PROFILE);
  const [localError, setLocalError] = useState("");

  useEffect(() => {
    if (!open) {
      return;
    }
    setDraft(normalizeProfile(profile));
    setStepIndex(0);
    setLocalError("");
  }, [open, profile]);

  if (!open) {
    return null;
  }

  const step = ONBOARDING_STEPS[stepIndex];
  const isLastStep = stepIndex === ONBOARDING_STEPS.length - 1;
  const currentValue = draft[step.key] || "";
  const canContinue = isFilled(currentValue);

  const onFieldChange = (field, value) => {
    setDraft((prev) => ({ ...prev, [field]: value }));
    if (localError) {
      setLocalError("");
    }
  };

  const goNext = async () => {
    if (!canContinue) {
      setLocalError("This field is required.");
      return;
    }

    if (!isLastStep) {
      setStepIndex((prev) => Math.min(prev + 1, ONBOARDING_STEPS.length - 1));
      return;
    }

    try {
      const result = await onSave(normalizeProfile(draft));
      if (result?.completed) {
        setLocalError("");
      }
    } catch (_error) {
      setLocalError("Could not save onboarding profile.");
    }
  };

  const goBack = () => {
    setLocalError("");
    setStepIndex((prev) => Math.max(prev - 1, 0));
  };

  return (
    <div className="onboarding-overlay" role="dialog" aria-modal="true" aria-label="Assistant onboarding">
      <div className="onboarding-panel">
        <div className="onboarding-header">
          <div>
            <span className="onboarding-kicker">First-time Setup</span>
            <h2>Let&apos;s configure your personal assistant</h2>
            <p>Answer five quick prompts so your secretary can respond with better context from day one.</p>
          </div>
          {completed && (
            <button type="button" className="secondary onboarding-close" onClick={onClose} disabled={busy}>
              Close
            </button>
          )}
        </div>

        <div className="onboarding-progress" aria-hidden="true">
          {ONBOARDING_STEPS.map((item, index) => (
            <div
              key={item.key}
              className={`onboarding-dot ${index === stepIndex ? "active" : ""} ${index < stepIndex ? "done" : ""}`}
            />
          ))}
        </div>

        <div className="onboarding-body">
          <h3>{step.title}</h3>
          <p>{step.hint}</p>

          {step.key === "tone" ? (
            <label>
              Preferred tone
              <select value={draft.tone} onChange={(event) => onFieldChange("tone", event.target.value)} disabled={busy}>
                {PREFERRED_TONE_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
          ) : step.key === "name" ? (
            <label>
              Name
              <input
                value={draft.name}
                onChange={(event) => onFieldChange("name", event.target.value)}
                placeholder={step.placeholder}
                disabled={busy}
              />
            </label>
          ) : (
            <label>
              {step.key === "goals" ? "Goals" : step.key === "routine" ? "Daily routine" : "Work/study focus"}
              <textarea
                value={currentValue}
                onChange={(event) => onFieldChange(step.key, event.target.value)}
                placeholder={step.placeholder}
                rows={4}
                disabled={busy}
              />
            </label>
          )}
        </div>

        <div className="onboarding-footer">
          <div className="onboarding-meta">
            Step {stepIndex + 1} of {ONBOARDING_STEPS.length}
            {status ? <span className="onboarding-status">{status}</span> : null}
            {localError ? <span className="onboarding-error">{localError}</span> : null}
          </div>
          <div className="row">
            <button type="button" className="secondary" onClick={goBack} disabled={stepIndex === 0 || busy}>
              Back
            </button>
            <button type="button" className="primary" onClick={goNext} disabled={busy}>
              {isLastStep ? (busy ? "Saving..." : "Finish setup") : "Continue"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

export default OnboardingFlow;
