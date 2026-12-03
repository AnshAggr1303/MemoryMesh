import { redirect } from "next/navigation";

// Search is a palette now (⌘K); the old route lands on the graph.
export default function Page() {
  redirect("/");
}
