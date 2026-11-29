# Deployment

StudySpot has one deployment target: AWS. The SvelteKit frontend is prerendered to S3 behind CloudFront, and the Django application runs as a Lambda function behind the same distribution, which strips the public `/api` prefix before Django sees the request so the application needs no second copy of its routes.

The `/favourites` route is a prerendered shell with no personal data. The existing CloudFront rewrite serves `/favourites.html` for direct visits and refreshes. The browser loads saved state through authenticated API requests. All favourites API responses, including errors, are `private` and `no-store`.

Imported spot detail pages are prerendered from the snapshot. Business listings use the static shell at `/spots/listing?id={id}`, which loads the public spot in the browser. Both pages fetch reviews at runtime.

Student profiles work the same way, for the same reason: the usernames are not known at build time, so `/people/profile?username={username}` is one prerendered shell that loads the public profile in the browser. Every route must set `prerender = true`; a route that does not is never written to the bucket, and a direct visit to it answers 404 rather than falling back to the app.

Apply the review reply migration before serving the updated review API. Publish the frontend after the migrated API is ready.

### Deploy moderation to an existing environment

Apply `accounts.0004_account_activity_permission`, `board.0003_moderation_verification`,
`spots.0016_moderation_verification`, and `communities.0023_reversible_message_hiding` before
serving the new API. Both Lambda functions use the same archive. A full Terraform apply updates
the API as well as the management function.

1. Run `just aws-build`. Plan and apply the management function only. Confirm the plan does not
   update the API function.

   ```shell
   terraform -chdir=infra/terraform plan -target=aws_lambda_function.manage
   terraform -chdir=infra/terraform apply -target=aws_lambda_function.manage
   ```

2. Run `just aws-migrate`. Stop if the invocation reports `FunctionError` or if the management
   response does not contain `"statusCode": 200`. A successful AWS invocation alone does not
   confirm that Django applied the migrations.
3. Run `just aws-plan` and `just aws-apply` to update the API. Then verify moderation with the
   checks below before running `just aws-frontend`.

If you cannot update the management function separately, take the affected routes offline before
applying the new packages. Keep them offline until migrations and API verification pass.

### Verify the moderation rollout

Keep listing submissions closed until a reviewer confirms the deployed workflow:

1. Enable Django admin with Terraform's `django_enable_admin` setting. Open `/admin/` on the
   API Gateway origin from `terraform -chdir=infra/terraform output -raw api_endpoint`. If the
   deployment has no Django superuser, [create the first administrator](#create-the-first-administrator).
   In **Users**, create a separate reviewer with **Staff status** on and **Superuser status** off.
   Grant the reviewer `spots.view_studyspot` and `spots.change_studyspot`.
2. Submit a test business listing. Confirm the owner sees **Pending approval** and an anonymous
   reader cannot find the listing in search or open its detail URL.
3. Sign in to Django admin as the reviewer and follow the [listing approval steps](api.md#managing-listings).
   Confirm the listing appears in search and opens publicly after approval.
4. Publish the frontend and open listing submissions only after those checks pass.

Before enabling chat moderation, grant `communities.change_message` and
`communities.change_directmessage` as appropriate. Existing delete permissions do not grant
Hide or Restore. Use the [staff permissions](board.md#reports-and-staff-access) to provision a
non-superuser chat moderator, then confirm that account can hide and restore a test message.

### Create the first administrator

Use this procedure only if the deployed database has no Django superuser. Run the recipe from
the checkout that built the deployed management Lambda. The recipe uses the locked Django
version, and the Lambda accepts only its own PBKDF2 iteration count. If bootstrap returns `400`
for a hash produced by the recipe, check that the local and deployed backend revisions match.
Apply the migrations first. Before enabling bootstrap, restrict `lambda:InvokeFunction` on the
management function to the deployment operator.

1. Enable bootstrap on the management function only:

   ```shell
   terraform -chdir=infra/terraform apply -target=aws_lambda_function.manage -var=django_admin_bootstrap=true
   ```

2. Run `just aws-bootstrap-admin` in a terminal. Use a unique password from a password manager.
   The command prompts without echo and sends a Django password hash, not the password.
   It creates `studyspot-bootstrap-admin` without granting access to any existing account.
3. Disable bootstrap, whether the command succeeded or failed:

   ```shell
   terraform -chdir=infra/terraform apply -target=aws_lambda_function.manage -var=django_admin_bootstrap=false
   ```

4. If Django admin is enabled, sign in on the API Gateway origin. Keep the bootstrap account for
   staff provisioning only. Use a separate, limited staff account for moderation.

| Part | How it is served | Driven by |
|---|---|---|
| Frontend | S3 behind CloudFront, prerendered with `adapter-static` | `just aws-frontend` |
| API | Lambda behind CloudFront `/api/*`, via API Gateway | `just aws-build`, `just aws-apply` |
| Database | RDS Postgres, private subnets | `just aws-migrate`, `just aws-load` |

```{important}
**There is no automatic deployment, and no per-pull-request preview.** Deploying is a deliberate act from a checkout with AWS credentials. A Terraform apply from CI would need long-lived AWS credentials in the repository, and a course project with one environment does not need them.

Reviewers therefore read the diff and run the change locally rather than opening a preview URL. If the team later wants previews, that is a second CloudFront distribution and a second Terraform workspace, not a setting.
```

GitHub Actions validates the repository, Compose topology, documentation, and Terraform configuration. It deploys nothing and holds no AWS credentials.

## Environments

```text
feature/* -> pull request, reviewed from the diff
                  |
                  v
              develop -> deployed by hand when the team wants it live
                  |
                  v
                main -> release
```

Developers work on short-lived feature branches and open pull requests into `develop`. Nobody pushes feature work directly to `develop`. A reviewed release pull request promotes `develop` into `main`.

Protect both long-lived branches with required checks, resolved conversations, and disabled force pushes and deletion. Repositories with independent reviewers can require approvals; a solo maintainer should leave the approval count at zero because GitHub does not allow authors to approve their own pull requests. A hotfix merged into `main` must immediately be merged back into `develop`.

Configure GitHub manually:

1. Protect `develop` and `main`.
2. Require `Repository checks`, `Terraform`, and `Container smoke test`.
3. Require resolved conversations and linear history; disable force pushes and deletion.
4. Use zero required approvals for a solo maintainer, or require approvals only when an independent reviewer is available.

No database secret belongs in GitHub Actions, because nothing in CI deploys.

## AWS

The deployment is Terraform in `infra/`: one CloudFront distribution splitting on path, S3 for the prerendered site, an API Gateway HTTP API in front of a Lambda function running Django through Mangum, and an RDS Postgres instance in private subnets. A second Lambda function runs Django management commands from inside the VPC, because the database has no public endpoint and `manage.py migrate` from a laptop cannot reach it.

A first deployment is seven commands:

```shell
just aws-init
just aws-build
just aws-apply
just aws-migrate
just aws-load
just aws-frontend
just aws-verify
```

For a frontend-only redeploy, run `just aws-frontend`. For a backend update that must migrate
before serving traffic, follow [Deploy moderation to an existing environment](#deploy-moderation-to-an-existing-environment).
For other backend updates, run `just aws-build`, `just aws-plan`, and `just aws-apply`.

`infra/README.md` is the source of truth for this target and is not duplicated here. Read it before the first apply: it covers what the stack costs and which lever reduces it, the AWS credentials the Terraform needs, why there is no NAT gateway, how the database password reaches the function, why Terraform state has to move off a laptop before anyone else touches the stack, and the three account constraints the configuration works around.

Two things are worth repeating because they are easy to discover too late:

- `just aws-db-stop` stops the database and bills storage only. AWS restarts a stopped instance automatically after seven days, so this is a recurring chore.
- `just aws-destroy` can delete the database, including accounts and private favourites. Terraform and `data/spots.json` cannot recreate user-owned data. Keep a recoverable backup outside the stack before destruction.

## Data and search state

`data/spots.json` is generated and committed, and the `load_spots` management command copies it into a Postgres database. On AWS, `infra/scripts/build-lambda.sh` bundles the snapshot into the deployment package and `just aws-load` loads it from inside the VPC, so the deployed API serves data as soon as that step has run once. Until it does, `GET /api/spots` returns an empty page rather than an error.

Locally the same step is `just load-data`, after `just start-db` and `just migrate`. The Compose backend runs migrations itself on startup but does not load data, so a fresh volume serves an empty page until you load one.

Search needs no separate deployed component. It is Postgres full text over a generated `tsvector` column, with `pg_trgm` similarity behind it for misspellings, so the only deployment step it requires is the migration that creates the column, the extension and their GIN indexes.

Business-owned spots, accounts, favourites, reviews, and replies are not rebuildable. Use a consistent full-database backup or RDS snapshot. See [Backup and consistent restore](database.md#backup-and-consistent-restore).

The loader preserves reviews and favourites when imported spot IDs survive. Removing an imported ID removes its reviews and favourites. Business listings and their data stay unchanged. Review removed IDs before running `just aws-load`.

The additive `accounts.0002` migration depends on `accounts.0001` and `spots.0012`. Deploy the feature-aware backend and management package, apply migrations, and then publish the favourites frontend. Take a recoverable backup before changing an existing database.

## Rollback

Choose an application revision compatible with the applied schema. Preserve the feature-aware management package when rolling back the API. Do not replace it with an older management package as part of the rollback. Republish the frontend from the chosen application revision with `just aws-frontend`.

Leave the additive favourites and review reply migrations applied during an application rollback. Reversing them deletes saved data. Reloading an older snapshot can also remove associated data when the snapshot omits imported spot IDs.

Do not roll back to an API that ignores moderation state. An older API can expose pending listings,
hidden posts, reviews, or chat messages, or accept requests from suspended accounts. Fix forward by
default. If you must roll back, use a build that enforces all current visibility and suspension
rules, or take the affected routes offline until a safe build is ready. Leave the moderation
migrations applied.

After replies have been written, keep a backend that knows the reply model on listing deletion requests. Older backend code does not include replies in Django's deletion cascade.

Keep the feature-aware management package and `load_spots` command available after an application rollback. Do not run `just aws-load` from an older checkout against a database containing favourites. Compatibility of an older loader with saved relationships is an operational prerequisite, not an assumed property. If a schema or data restore is necessary, use a consistent full-database backup and account for writes made since that backup.
