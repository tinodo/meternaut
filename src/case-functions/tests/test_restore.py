"""cases/restore.py: the Bicep file that makes a deleted resource again, from the row that Azure Resource Graph returned for it."""
import datetime as dt
import unittest

import support  # noqa: F401  (puts the app on the path)
from cases import restore

NOW = dt.datetime(2026, 12, 2, 18, 0, tzinfo=dt.timezone.utc)
SUB = "bbbbbbbb-2222-4333-9444-555555555555"
GROUP = f"/subscriptions/{SUB}/resourceGroups/rg-fabrikam-net"
SUBNET = f"{GROUP}/providers/Microsoft.Network/virtualNetworks/vnet-1/subnets/snet-1"
SERVICE = f"/subscriptions/{SUB}/resourceGroups/rg-fabrikam-api/providers/Microsoft.ApiManagement/service/apim-1"


def endpoint(**more) -> dict:
    return {
        "id": f"{GROUP}/providers/Microsoft.Network/privateEndpoints/pe-fabrikam-1", "name": "pe-fabrikam-1", "type": "microsoft.network/privateendpoints", "location": "swedencentral",
        "tags": {"SecurityControl": "Ignore", "hidden-link:/x": "y"},
        "properties": {
            "provisioningState": "Succeeded", "resourceGuid": "6f1c", "subnet": {"id": SUBNET}, "networkInterfaces": [{"id": f"{GROUP}/providers/Microsoft.Network/networkInterfaces/pe-fabrikam-1.nic"}],
            "customNetworkInterfaceName": "pe-fabrikam-1-nic", "customDnsConfigs": [{"fqdn": "apim-1.azure-api.net", "ipAddresses": ["10.0.0.4"]}],
            "privateLinkServiceConnections": [{
                "name": "pe-fabrikam-1", "id": f"{GROUP}/x", "etag": "W/\"1\"", "type": "Microsoft.Network/privateEndpoints/privateLinkServiceConnections",
                "properties": {"provisioningState": "Succeeded", "privateLinkServiceId": SERVICE, "groupIds": ["Gateway"],
                               "privateLinkServiceConnectionState": {"status": "Disconnected", "description": "removed", "actionsRequired": "None"}}}],
            "manualPrivateLinkServiceConnections": []},
        **more}


EXPECTED_ENDPOINT = f"""// Makes the private endpoint pe-fabrikam-1 again, as it was read on 2026-12-02.
// Deploy it to the resource group rg-fabrikam-net: az deployment group create --resource-group "rg-fabrikam-net" --template-file restore-pe-fabrikam-1.bicep
// The owner of the service has to approve the connection again.
// The DNS zone group of the endpoint is not part of this file, so its DNS records are not made again.

resource restored 'Microsoft.Network/privateEndpoints@2024-05-01' = {{
  name: 'pe-fabrikam-1'
  location: 'swedencentral'
  tags: {{
    SecurityControl: 'Ignore'
    'hidden-link:/x': 'y'
  }}
  properties: {{
    subnet: {{
      id: '{SUBNET}'
    }}
    customNetworkInterfaceName: 'pe-fabrikam-1-nic'
    privateLinkServiceConnections: [
      {{
        name: 'pe-fabrikam-1'
        properties: {{
          privateLinkServiceId: '{SERVICE}'
          groupIds: [
            'Gateway'
          ]
        }}
      }}
    ]
  }}
}}
"""


class AFileThatMakesTheResourceAgain(unittest.TestCase):
    def test_a_private_endpoint_comes_back_as_it_was_read_and_without_what_azure_sets_by_itself(self):
        made = restore.restore_of(endpoint(), NOW)
        self.assertEqual(made["bicep"], EXPECTED_ENDPOINT)
        self.assertEqual(made["file"], "restore-pe-fabrikam-1.bicep")
        self.assertEqual(made["readAt"], "2026-12-02")
        self.assertEqual(made["notes"], ["The owner of the service has to approve the connection again.",
                                          "The DNS zone group of the endpoint is not part of this file, so its DNS records are not made again."])
        for gone in ("provisioningState", "resourceGuid", "networkInterfaces", "customDnsConfigs", "etag", "privateLinkServiceConnectionState", "Disconnected"):
            self.assertNotIn(gone, made["bicep"])

    def test_a_property_that_azure_adds_later_never_reaches_the_file(self):
        row = endpoint()
        row["properties"]["somethingNew"] = {"a": 1}
        row["properties"]["privateLinkServiceConnections"][0]["properties"]["newState"] = "x"
        self.assertEqual(restore.restore_of(row, NOW)["bicep"], EXPECTED_ENDPOINT, "only what a kind lists goes in")

    def test_every_string_is_escaped_so_that_no_text_of_the_estate_can_leave_its_string(self):
        row = endpoint(tags={"owner": "o'neil\\x\nline", "cost": "${deployer().objectId}"})
        text = restore.restore_of(row, NOW)["bicep"]
        self.assertIn("owner: 'o\\'neil\\\\x\\nline'", text)
        self.assertIn("cost: '\\${deployer().objectId}'", text)
        self.assertEqual(len([line for line in text.splitlines() if line.startswith("resource ")]), 1)

    def test_a_name_with_a_new_line_cannot_make_a_line_of_the_header(self):
        row = endpoint(name="pe\n// injected")
        made = restore.restore_of(row, NOW)
        lines = made["bicep"].splitlines()
        self.assertEqual([line for line in lines if line.lstrip().startswith("injected") or line.startswith("// injected")], [], "no line starts with the text after the new line")
        self.assertIn("// Makes the private endpoint pe // injected again, as it was read on 2026-12-02.", lines)
        self.assertIn("  name: 'pe\\n// injected'", lines, "and the name itself keeps its new line as an escape")
        self.assertEqual(made["file"], "restore-pe-injected.bicep")

    def test_a_kind_that_is_not_listed_a_row_with_no_name_or_place_and_a_value_that_is_no_row_have_no_file(self):
        for row in ({**endpoint(), "type": "microsoft.compute/snapshots"}, {**endpoint(), "type": "microsoft.compute/virtualmachines"}, {**endpoint(), "name": ""}, {**endpoint(), "location": ""},
                    {k: v for k, v in endpoint().items() if k != "type"}, None, "x", [], 5):
            with self.subTest(str(row)[:60]):
                self.assertIsNone(restore.restore_of(row, NOW))

    def test_a_file_that_would_be_longer_than_the_limit_is_not_kept(self):
        row = endpoint(tags={f"key{n}": "v" * 80 for n in range(200)})
        self.assertIsNone(restore.restore_of(row, NOW))
        self.assertLessEqual(len(restore.restore_of(endpoint(), NOW)["bicep"]), restore.MAX_CHARS)

    def test_a_disk_is_made_again_empty_and_takes_the_numbers_of_operations_only_where_its_kind_does(self):
        disk = {"id": f"{GROUP}/providers/Microsoft.Compute/disks/disk-1", "name": "disk-1", "type": "microsoft.compute/disks", "location": "westeurope", "tags": {},
                "sku": {"name": "Premium_LRS", "tier": "Premium"}, "zones": ["1"],
                "properties": {"diskSizeGB": 128, "diskState": "Unattached", "timeCreated": "x", "tier": "P10", "diskIOPSReadWrite": 500, "diskMBpsReadWrite": 100,
                               "creationData": {"createOption": "Copy", "sourceResourceId": "/x"}, "networkAccessPolicy": "AllowAll", "provisioningState": "Succeeded"}}
        text = restore.restore_of(disk, NOW)["bicep"]
        self.assertIn("resource restored 'Microsoft.Compute/disks@2024-03-02' = {", text)
        self.assertIn("      createOption: 'Empty'", text)
        for gone in ("sourceResourceId", "Copy", "diskState", "timeCreated", "diskIOPSReadWrite", "provisioningState", "tier: 'Premium'"):
            self.assertNotIn(gone, text)
        self.assertIn("diskSizeGB: 128", text)
        self.assertIn("// The disk is made again empty: its data is not part of this file.", text)
        ultra = {**disk, "sku": {"name": "UltraSSD_LRS"}}
        self.assertIn("diskIOPSReadWrite: 500", restore.restore_of(ultra, NOW)["bicep"])
        self.assertIn("diskMBpsReadWrite: 100", restore.restore_of(ultra, NOW)["bicep"])

    def test_a_network_interface_keeps_a_static_private_address_and_leaves_a_dynamic_one_to_azure(self):
        def nic(method):
            return {"id": f"{GROUP}/providers/Microsoft.Network/networkInterfaces/nic-1", "name": "nic-1", "type": "microsoft.network/networkinterfaces", "location": "westeurope", "tags": {},
                    "properties": {"macAddress": "x", "enableIPForwarding": False, "ipConfigurations": [{"name": "ipconfig1", "id": "/i", "etag": "e", "properties": {
                        "primary": True, "privateIPAllocationMethod": method, "privateIPAddress": "10.0.0.5", "subnet": {"id": SUBNET}}}]}}
        dynamic, static = restore.restore_of(nic("Dynamic"), NOW)["bicep"], restore.restore_of(nic("Static"), NOW)["bicep"]
        self.assertNotIn("10.0.0.5", dynamic)
        self.assertIn("privateIPAddress: '10.0.0.5'", static)
        self.assertIn("enableIPForwarding: false", dynamic, "a false that was read is kept: it is a value, and not nothing")
        self.assertNotIn("macAddress", dynamic)

    def test_every_other_listed_kind_makes_a_file_of_its_own_type_and_note(self):
        rows = {"microsoft.network/publicipaddresses": ("Microsoft.Network/publicIPAddresses", "may not be given again", {"sku": {"name": "Standard", "tier": "Regional"}, "zones": ["1", "2"],
                                                                                                                      "properties": {"publicIPAllocationMethod": "Static", "ipAddress": "20.1.1.1"}}),
                "microsoft.network/natgateways": ("Microsoft.Network/natGateways", "subnets that used it", {"sku": {"name": "Standard"}, "properties": {"idleTimeoutInMinutes": 4,
                                                                                                                                                     "publicIpAddresses": [{"id": f"{GROUP}/p"}]}}),
                "microsoft.network/loadbalancers": ("Microsoft.Network/loadBalancers", "sent traffic", {"sku": {"name": "Standard", "tier": "Regional"}, "properties": {
                    "frontendIPConfigurations": [{"name": "fe", "id": "/f", "properties": {"privateIPAllocationMethod": "Dynamic", "privateIPAddress": "10.0.0.9", "subnet": {"id": SUBNET}}}],
                    "backendAddressPools": [{"name": "pool", "id": "/b", "properties": {"loadBalancerBackendAddresses": []}}]}})}
        for kind, (declared, note, more) in rows.items():
            with self.subTest(kind):
                row = {"id": f"{GROUP}/providers/{declared}/thing-1", "name": "thing-1", "type": kind, "location": "westeurope", "tags": {"a": "b"}, **more}
                made = restore.restore_of(row, NOW)
                self.assertIn(f"resource restored '{declared}@2024-05-01' = {{", made["bicep"])
                self.assertTrue(any(note in line for line in made["notes"]), made["notes"])
                self.assertNotIn("ipAddress", made["bicep"].replace("privateIPAddress", "").replace("publicIPAddress", ""))
                self.assertNotIn("10.0.0.9", made["bicep"])
                self.assertNotIn("loadBalancerBackendAddresses", made["bicep"])

    def test_the_name_of_the_file_holds_no_character_that_a_file_name_may_not_hold(self):
        for name, said in (("pe-fabrikam-1", "restore-pe-fabrikam-1.bicep"), ("a b/c", "restore-a-b-c.bicep"), ("..\\x", "restore-..-x.bicep"), ("***", "restore-resource.bicep"), ("x" * 90, f"restore-{'x' * 60}.bicep")):
            self.assertEqual(restore.file_name(name), said, name)

    def test_the_resource_group_is_read_from_the_id_and_a_row_without_one_says_so(self):
        text = restore.restore_of({**endpoint(), "id": "/subscriptions/x/other"}, NOW)["bicep"]
        self.assertIn("// Deploy it to its resource group: az deployment group create --resource-group \"<resource group>\" --template-file restore-pe-fabrikam-1.bicep", text)
        odd = restore.restore_of({**endpoint(), "id": f"/subscriptions/{SUB}/resourceGroups/rg$(x)/providers/Microsoft.Network/privateEndpoints/p"}, NOW)["bicep"]
        self.assertNotIn("$(x)", odd, "a group name with a character that a shell reads is not put in a command")

    def test_a_character_that_hides_or_reorders_text_is_an_escape_in_the_file_and_gone_from_a_comment(self):
        made = restore.restore_of(endpoint(name="pe\u202eevil\u200b", tags={"note": "a\u2028b\u202ec"}), NOW)
        text = made["bicep"]
        for hidden in ("\u202e", "\u200b", "\u2028"):
            self.assertNotIn(hidden, text)
        self.assertIn("// Makes the private endpoint peevil again", text)
        self.assertIn("name: 'pe\\u{202e}evil\\u{200b}'", text)
        self.assertIn("note: 'a\\u{2028}b\\u{202e}c'", text)

    def test_a_kept_file_is_accepted_only_whole_and_of_the_current_version(self):
        made = restore.restore_of(endpoint(), NOW)
        self.assertEqual(restore.kept(made), {**made, "notes": made["notes"]})
        for broken in (None, "x", [], {}, {**made, "file": "../x.bicep"}, {**made, "file": "restore-a b.bicep"}, {**made, "bicep": ""}, {**made, "bicep": "x" * (restore.MAX_CHARS + 1)},
                       {**made, "bicep": "no resource here"}, {**made, "notes": "x"}, {**made, "notes": [1]}, {**made, "readAt": "yesterday"}, {**made, "v": 0}, {k: v for k, v in made.items() if k != "v"}):
            with self.subTest(str(broken)[:50]):
                self.assertIsNone(restore.kept(broken))
        self.assertEqual(restore.kept({**made, "notes": ["n"] * 9, "extra": 1})["notes"], ["n"] * 4, "no more notes than a file has, and nothing that the builder did not write")
        self.assertNotIn("extra", restore.kept({**made, "extra": 1}))

    def test_a_file_is_read_again_when_there_is_none_a_week_old_or_an_older_one(self):
        made = restore.restore_of(endpoint(), NOW)
        self.assertTrue(restore.due(None, NOW))
        self.assertTrue(restore.due({**made, "v": 0}, NOW))
        self.assertFalse(restore.due(made, NOW + dt.timedelta(days=6)))
        self.assertTrue(restore.due(made, NOW + dt.timedelta(days=8)))

    def test_only_a_disk_loses_its_data_and_only_a_listed_kind_has_a_file(self):
        self.assertFalse(restore.restore_of(endpoint(), NOW)["data"])
        disk = {"id": f"{GROUP}/providers/Microsoft.Compute/disks/disk-1", "name": "disk-1", "type": "microsoft.compute/disks", "location": "westeurope", "sku": {"name": "Premium_LRS"},
                "properties": {"diskSizeGB": 8}}
        self.assertTrue(restore.restore_of(disk, NOW)["data"])
        self.assertTrue(restore.has_file("Microsoft.Network/privateEndpoints"))
        self.assertFalse(restore.has_file("microsoft.compute/snapshots"))
        self.assertFalse(restore.has_file(None))

    def test_the_query_that_reads_the_rows_takes_only_ids_of_one_resource_of_the_top_level(self):
        one = f"{GROUP}/providers/Microsoft.Network/privateEndpoints/pe-1"
        query = restore.read_query([one, one.replace("pe-1", "pe-2")])
        self.assertTrue(query.startswith("// meternaut:restore-read\nresources\n| where id in~ ('"))
        self.assertIn(f"'{one}', '", query)
        for bad in ("", "x", f"{one}' or 1==1 //", f"{one}/privateLinkServiceConnections/c", f"{one}\n| project x", f"/subscriptions/{SUB}/resourceGroups/g/providers/Microsoft.Network/privateEndpoints/a'b"):
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    restore.read_query([one, bad])
        with self.assertRaises(ValueError):
            restore.read_query([])


if __name__ == "__main__":
    unittest.main()
