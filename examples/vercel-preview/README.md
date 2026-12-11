# RoleTrail job discovery preview

This static site has five fictional listings, job filters and vacancy details. The recruitment-agency example shows how to keep track of an undisclosed client. Filtering and detail views run in the browser. Everything needed to serve the demo is in this directory. It requires zero application credentials.

## Run locally

From the directory containing this README and `vercel.json`, run the following command.

~~~sh
python -m http.server 8000 --bind 127.0.0.1 --directory public
~~~

Open http://127.0.0.1:8000 and choose **Recruitment agency** in the source filter.

## Deploy with the Vercel CLI

Install a current Node.js LTS with npm. In a Git checkout, open `examples/vercel-preview`. With the standalone ZIP, extract it and open the folder containing `vercel.json`.

~~~sh
npx vercel@latest login
npx vercel@latest link
~~~

Select your account and a new project, choose the current directory, and use framework **Other** with output directory **public**. Leave the install and build commands empty. If the preview should be private, choose **Security → Deployment Protection → Vercel Authentication → All Deployments** in that project before publishing. Then run the following command.

~~~sh
npx vercel@latest deploy
~~~

Open the printed preview URL. For a restricted preview, verify the sign-in prompt in a signed-out browser. To make the same fictional demo the project's production deployment, run `npx vercel@latest deploy --prod`.

## Use Git integration

Import the repository into a new Vercel project. Select `examples/vercel-preview` as the **Root Directory**. If you copied this example to its own repository, select `.`. Confirm framework **Other**, output **public**, and blank build and install commands. A Git import can publish its production branch immediately.

The working agents, SQLite database, connector credentials and application review run in the local RoleTrail installation. The project guide describes what a live hosted version needs.

[Vercel CLI](https://vercel.com/docs/cli/deploy) · [Build settings](https://vercel.com/docs/builds/configure-a-build) · [Deployment protection](https://vercel.com/changelog/protect-production-deployments-for-free-on-every-plan)
