// Copy to config.js and fill in from the stack outputs:
//   aws cloudformation describe-stacks --stack-name trustfeed-app --region ap-south-1 --query "Stacks[0].Outputs"
// These two values are not secrets (they are visible to any browser using the app), but config.js is gitignored anyway.
window.TRUSTFEED = {
  apiUrl: "https://XXXXXXXXXX.execute-api.ap-south-1.amazonaws.com",
  clientId: "xxxxxxxxxxxxxxxxxxxxxxxxxx",
  region: "ap-south-1",
  googleClientId: "xxxxxxxxxxxx-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx.apps.googleusercontent.com",
};
