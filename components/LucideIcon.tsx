import { icons, type LucideProps } from "lucide-react";

export function LucideIcon({ name, ...props }: LucideProps & { name: string }) {
  if (!Object.hasOwn(icons, name)) return null;
  const Icon = icons[name as keyof typeof icons];
  return <Icon {...props} />;
}

export default LucideIcon;
