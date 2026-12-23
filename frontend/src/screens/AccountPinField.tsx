import { Field, TextInput } from '../ui/kit';

/** The account PIN field the sensitive dialogs share: sent as X-Account-Pin, never stored. */
export function AccountPinField({
  value,
  onChange,
  help = "The customer's account PIN (6 to 8 digits), checked by the server for prepaid lines.",
}: {
  value: string;
  onChange: (value: string) => void;
  help?: string;
}) {
  return (
    <Field label="Account PIN" help={help}>
      <TextInput
        type="password"
        inputMode="numeric"
        aria-label="Account PIN"
        autoComplete="off"
        data-ui="ui.security.accountPin"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </Field>
  );
}
