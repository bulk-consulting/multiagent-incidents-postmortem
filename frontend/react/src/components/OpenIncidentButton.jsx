// The button of the answer "already under investigation": it opens that investigation, so the user can continue there.
// report.related_incident = { incident_id, title }. The other answers have no button.
// Answers saved before this field existed are kind "related_incident" but have related_incident = null: no button.
export default function OpenIncidentButton({ report, onOpen, disabled }) {
  if (!report || report.kind !== "related_incident" || !report.related_incident) {
    return null;
  }

  const incidentId = report.related_incident.incident_id;

  return (
    <div className="open-incident">
      <button onClick={() => onOpen(incidentId)} disabled={disabled}>
        Open investigation {incidentId}
      </button>
    </div>
  );
}
