# Free infrastructure feasibility

Reviewed December 3, 2026. No cloud services were provisioned during the review.

| Component | Verified | Deployment decision |
| --- | --- | --- |
| OCI AMD | Oracle lists up to two Always Free E2.1.Micro instances in the tenancy's home region. Each has 1 GB RAM and a 1/8 OCPU allocation with burst capacity. Oracle may reclaim idle instances. | The CPU architecture can host x86-64 Wine. Actual home-region capacity, MT5 startup memory, runtime stability and broker connectivity require a real VM test. Run the backend and MT5 on separate hosts if memory pressure warrants it. |
| OCI Arm | Oracle currently documents up to 2 A1 OCPUs and 12 GB total in the free allocation. | Suitable candidate for the Python service. The MT5 wheel is Windows x86-64 and MetaQuotes' Linux installer uses Wine. Native ARM MT5 and x86 emulation reliability remain unverified. |
| MT5 | MetaQuotes documents installation on supported Linux distributions using Wine. The official Python package distributes Windows x86-64 wheels. An existing Windows workspace has Exness MT5 and a previously verified demo session. | Use outbound MQL5 HTTPS for the proposed hosted bridge. Keep the native Windows Python package limited to the Windows feasibility probe. |
| Vercel | Hobby is intended for eligible personal, non-commercial use. Function execution is bounded. | Deploy the frontend only. A separate service owns the continuous worker, database connection and bridge endpoint. |
| Supabase | The Free plan provides 500 MB of PostgreSQL storage per project and can pause low-activity projects. | Apply and test tenant policies and retention before relying on it. Keep the broker adapter fail-closed during a database outage. |
| OpenAI | Official API models, pricing and access are model and account dependent. ChatGPT billing and API billing are separate. | Use the officially listed model only after verifying the actual account can call it. Start with credentials omitted and the budget capped. No promotional credit is assumed. |

Primary sources

- [Oracle Always Free limits and reclamation](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
- [MetaTrader on Linux](https://www.metatrader5.com/en/terminal/help/start_advanced/install_linux)
- [MetaTrader 5 Python package distribution](https://pypi.org/project/MetaTrader5/)
- [Vercel Hobby plan](https://vercel.com/docs/plans/hobby)
- [Supabase free Postgres](https://supabase.com/kb/faqs/platform/free-postgres-for-side-projects)
- [OpenAI API pricing](https://developers.openai.com/api/docs/pricing)

Free cloud validation requires an eligible OCI tenancy, home region and an available x86-64 compute instance. On that VM, log in to Exness demo, run the signed bridge, verify timestamps and contract sizes, reconcile a minimum-size demo round trip and record memory, CPU, reconnects and journal errors over at least 48 hours of market time. The cloud order round trip and stability run have not been completed. An existing Windows host can validate the protocol while this is pending. A dedicated x86-64 Windows VPS is a compatibility alternative if OCI is unavailable, with vendor-specific price and licensing to verify before any purchase.
