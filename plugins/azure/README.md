# Microsoft Entra sign-in for Gemma

Tokens from whoever is signed in to the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli), for a plugin's sign-in to use:

```python
from gemma import Bearer, Plugin, Service
from gemma_azure import AzureCli

things = Service("things", "https://api.example.com", Bearer(AzureCli(tenant="...", scope="api://things/.default")))

plugin = Plugin(services=[things])
```

`azure_user` returns the name of whoever is signed in.
