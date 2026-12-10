import { useQuery } from "@tanstack/react-query";
import { useId } from "react";
import type { ModelRef, Price, Provider } from "../api/types";
import { useApi, useAuth, useBots } from "../app/context";
import { BotForm } from "../lib/botForm";
import { SelectField } from "./ui";

export function BotSelect({ value, onChange, label = "Bot", allowAll }: { value: string; onChange: (id: string) => void; label?: string; allowAll?: boolean }) {
  const { bots } = useBots();
  return (
    <SelectField
      label={label}
      value={value}
      onChange={onChange}
      placeholder={allowAll ? "All bots" : "Choose a bot"}
      options={bots.map((b) => ({ value: b.id, label: b.name }))}
    />
  );
}

export function useModelCatalog(): { providers: Provider[]; prices: Price[] } {
  const api = useApi();
  // Model lists come from the providers area; without access there is nothing to ask for.
  const enabled = useAuth().can("providers", "view");
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api.providers(), enabled });
  const prices = useQuery({ queryKey: ["prices"], queryFn: () => api.prices(), enabled });
  return { providers: providers.data?.items ?? [], prices: prices.data?.items ?? [] };
}

/** Provider dropdown plus a model-name box that suggests names from the price table. */
export function ModelPicker({
  label, value, onChange, optional = false, error,
}: {
  label: string;
  value: ModelRef | null;
  onChange: (ref: ModelRef | null) => void;
  optional?: boolean;
  error?: string;
}) {
  const { providers, prices } = useModelCatalog();
  const listId = useId();
  const provider = providers.find((p) => p.id === value?.provider_id);
  const suggestions = prices.filter((p) => p.provider_kind === provider?.kind);
  return (
    <fieldset>
      <legend>{label}</legend>
      <div className="grid cols-2">
        <SelectField
          label="Provider"
          value={value?.provider_id ?? ""}
          placeholder={optional ? "None" : "Choose a provider"}
          options={providers.map((p) => ({ value: p.id, label: p.name }))}
          onChange={(id) => onChange(id ? { provider_id: id, model_name: value?.model_name ?? "" } : null)}
        />
        <label className="field">
          <span className="lbl">Model</span>
          <input
            list={listId}
            value={value?.model_name ?? ""}
            disabled={!value}
            maxLength={200}
            onChange={(e) => value && onChange({ ...value, model_name: e.target.value })}
            placeholder="model name"
          />
          <datalist id={listId}>
            {suggestions.map((s) => (
              <option key={s.id} value={s.model_name} />
            ))}
          </datalist>
        </label>
      </div>
      {error && <div className="err">{error}</div>}
    </fieldset>
  );
}

/** Same picker over the string form used by bot drafts. */
export function ModelPickerText({ label, value, onChange, optional }: { label: string; value: string; onChange: (v: string) => void; optional?: boolean }) {
  const ref = BotForm.decodeModel(value);
  const { providers } = useModelCatalog();
  // A provider with no model typed yet is kept as "id::" so the picker does not reset.
  const loose = !ref && value.includes(BotForm.modelSeparator) ? value.split(BotForm.modelSeparator)[0] : null;
  const current: ModelRef | null = ref ?? (loose && providers.some((p) => p.id === loose) ? { provider_id: loose, model_name: "" } : null);
  return (
    <ModelPicker
      label={label}
      optional={optional}
      value={current}
      onChange={(r) => onChange(r ? `${r.provider_id}${BotForm.modelSeparator}${r.model_name}` : "")}
    />
  );
}
