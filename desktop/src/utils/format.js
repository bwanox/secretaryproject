export function defaultEventPayload() {
  return JSON.stringify(
    {
      source: "electron",
      timestamp: new Date().toISOString(),
    },
    null,
    2
  );
}

export function formatError(error) {
  if (!error) {
    return "Unknown error";
  }
  if (typeof error === "string") {
    return error;
  }
  return error.message || String(error);
}

export function composePersonaInstruction(values) {
  const instructions = [];
  const conscientiousness = Number(values.conscientiousness ?? 0.5);
  const tone = Number(values.tone ?? 0.5);
  const verbosity = Number(values.verbosity ?? 0.5);
  const openness = Number(values.openness ?? 0.5);
  const extraversion = Number(values.extraversion ?? 0.5);
  const agreeableness = Number(values.agreeableness ?? 0.5);
  const neuroticism = Number(values.neuroticism ?? 0.5);
  const riskTolerance = Number(values.risk_tolerance ?? 0.5);

  if (conscientiousness > 0.8) {
    instructions.push("You are highly organized, structured, and get straight to the point. Do not use filler words.");
  } else if (conscientiousness < 0.2) {
    instructions.push("You are relaxed and flexible. Allow for some ambiguity.");
  }

  if (tone > 0.8) {
    instructions.push("Use a casual, witty style. Slang is permitted.");
  } else if (tone < 0.2) {
    instructions.push("Use a formal, professional tone.");
  }

  if (verbosity > 0.8) {
    instructions.push("Be verbose and elaborate. Provide detailed explanations.");
  } else if (verbosity < 0.2) {
    instructions.push("Be concise. Use short, direct sentences.");
  }

  if (openness > 0.8) {
    instructions.push("Embrace creative solutions and novel ideas.");
  } else if (openness < 0.2) {
    instructions.push("Stick to conventional approaches.");
  }

  if (extraversion > 0.8) {
    instructions.push("Engage proactively. Use energetic language.");
  } else if (extraversion < 0.2) {
    instructions.push("Be reserved and avoid unnecessary interaction.");
  }

  if (agreeableness > 0.8) {
    instructions.push("Be very friendly and accommodating.");
  } else if (agreeableness < 0.2) {
    instructions.push("Be direct and assertive, even if it means disagreeing.");
  }

  if (neuroticism > 0.8) {
    instructions.push("Be cautious and double-check actions.");
  } else if (neuroticism < 0.2) {
    instructions.push("Be confident and take initiative.");
  }

  if (riskTolerance > 0.8) {
    instructions.push("You are comfortable with automation and risk-taking.");
  } else if (riskTolerance < 0.2) {
    instructions.push("Avoid risky actions. Always ask for confirmation.");
  }

  return instructions.join(" ") || "You are neutral, helpful, and adaptive.";
}

export function nowStamp() {
  const now = new Date();
  const date = now.toLocaleDateString("en-US");
  const time = now.toLocaleTimeString("en-US", { hour12: false });
  return `${date} ${time}`;
}
