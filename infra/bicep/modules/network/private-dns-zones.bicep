// Private DNS zones for the ContentFlow private endpoints.
// createZones = true creates the zones in this module's resource group; false reuses existing
// zones there (for example the central zones of an Azure Landing Zone hub) and only adds links.

@description('Private DNS zone names')
param zoneNames string[]

@description('Create the zones (false: the zones already exist in this resource group)')
param createZones bool = true

@description('Virtual networks to link to every zone')
param vnetIds string[] = []

@description('Tags for resources')
param tags object = {}

resource zones 'Microsoft.Network/privateDnsZones@2024-06-01' = [
  for zoneName in zoneNames: if (createZones) {
    name: zoneName
    location: 'global'
    tags: tags
  }
]

var links = flatten(map(zoneNames, zoneName => map(vnetIds, vnetId => {
  zoneName: zoneName
  vnetId: vnetId
})))

resource vnetLinks 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = [
  for link in links: {
    #disable-next-line use-parent-property
    name: '${link.zoneName}/link-${last(split(link.vnetId, '/'))}-${take(uniqueString(link.vnetId), 6)}'
    location: 'global'
    tags: tags
    properties: {
      registrationEnabled: false
      virtualNetwork: {
        id: link.vnetId
      }
    }
    dependsOn: [
      zones
    ]
  }
]

output zoneIds object = toObject(zoneNames, zoneName => zoneName, zoneName => resourceId('Microsoft.Network/privateDnsZones', zoneName))
