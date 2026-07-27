# Security policy

Do not publish passwords, session tokens, API credentials, delivery-point
identifiers, or diagnostic archives in an issue.

If you find a vulnerability or accidentally expose a credential, contact the
repository owner privately through their GitHub profile. Revoke or rotate any
actual credential immediately; deleting a value from the latest commit is not
enough once it has entered Git history.

The integration retrieves Ecofix's public Firebase web configuration from the
official HTTPS portal during login. No Firebase API key is embedded in this
repository.
