import DomainHeader from "./DomainHeader.jsx";

function PersonaDomain({
  traitGroups,
  personaUsername,
  setPersonaUsername,
  personaStatus,
  personaDirty,
  traitValues,
  personaPreview,
  onLoadPersona,
  onSavePersona,
  onPreviewPersona,
  onResetPersona,
  onTraitChange,
}) {
  return (
    <div className="domain domain-animate">
      <DomainHeader title="Persona" subtitle="Edit persona in Settings" />

      <section className="section grow">
        <div className="section-title">Current Instruction</div>
        <div className="output mono">{personaPreview}</div>
      </section>
    </div>
  );
}

export default PersonaDomain;
