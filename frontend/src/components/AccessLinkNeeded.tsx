/** The page shown instead of the dashboard when the API answered 401 (see `isAccessLinkNeeded` in
 * api/client.ts): how to get the link that sets the access token. */
export function AccessLinkNeeded() {
  return (
    <main className="page">
      <p className="message error">
        This dashboard needs its access link. Run <code>tracker url</code> on the machine that serves it and open the
        link it prints.
      </p>
    </main>
  );
}
