/** Join conditional class names: cx("btn", active && "bg", count > 0 && "warn") */
export function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}
