import { Link } from "react-router";

function StatusPage({ code, title, message }: { code: string; title: string; message: string }) {
  return (
    <div className="flex flex-col items-center justify-center py-24 text-center">
      <p className="text-sm font-semibold text-brand-700">{code}</p>
      <h1 className="mt-2 text-2xl font-semibold text-slate-900">{title}</h1>
      <p className="mt-2 max-w-md text-sm text-slate-500">{message}</p>
      <Link to="/" className="mt-6 text-sm font-medium text-brand-700 hover:text-brand-800">
        Back to dashboard
      </Link>
    </div>
  );
}

export function ForbiddenPage() {
  return <StatusPage code="403" title="Access restricted" message="Your role does not have permission to view this page." />;
}

export function NotFoundPage() {
  return <StatusPage code="404" title="Page not found" message="The page you are looking for does not exist or was moved." />;
}
