/** Shared app-password rule. Keep in sync with backend/app/schemas.py. */
export const PASSWORD_RULE =
  "At least 8 characters, including 1 uppercase letter, 1 number and 1 special character.";

export function passwordProblem(password: string): string | null {
  if (password.length < 8) return "Password must be at least 8 characters.";
  if (!/[A-Z]/.test(password)) return "Password must include at least 1 uppercase letter.";
  if (!/\d/.test(password)) return "Password must include at least 1 number.";
  if (!/[^A-Za-z0-9\s]/.test(password)) {
    return "Password must include at least 1 special character.";
  }
  return null;
}
