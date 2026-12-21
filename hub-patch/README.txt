Group portal (repo BSC23609/bsg-hub) change for the Production app.
Copy app/seed.py and tests/test_hub.py over the same files in the bsg-hub repo and push.
Adds the "Production" tile (key: production, company BSC, url https://production.bharatsteels.in,
identity = email, receiver /auth/sso). It starts as a plain link; switch it to Single sign-on in
Admin -> Apps once the tunnel is live, and copy its secret into the Production app's config.ini [sso] secret.
First access is given to ai@bharatsteels.in; grant others in Admin.
