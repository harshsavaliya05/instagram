function Card({ title, text }: { title: string; text: string }) {
  return (
    <div className="rounded-xl border border-border bg-card p-5 text-card-foreground">
      <h2 className="text-sm font-semibold">{title}</h2>
      <p className="mt-1 text-sm text-muted-foreground">{text}</p>
    </div>
  );
}

export function Dashboard() {
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">Dashboard</h1>
        <p className="text-sm text-muted-foreground">
          Overview of monitored accounts. Full widgets arrive in the next step.
        </p>
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Card title="Monitored accounts" text="0 connected" />
        <Card title="Active sessions" text="0 live" />
        <Card title="New posts (24h)" text="0" />
        <Card title="New stories (24h)" text="0" />
      </div>
    </div>
  );
}

export function Placeholder({ title, text }: { title: string; text: string }) {
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">{title}</h1>
        <p className="text-sm text-muted-foreground">{text}</p>
      </div>
      <div className="rounded-xl border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
        This page is under construction and will be built in the next step.
      </div>
    </div>
  );
}
