#!/usr/bin/env bash
#
# Social Wars in Azure, in the virtual machine that the free account includes. See deploy/README.md
# Run it in the Cloud Shell (Bash) of https://portal.azure.com/ :
#
#     bash azure.sh            creates the server and installs the game
#     bash azure.sh update     updates the game
#     bash azure.sh enter      opens a console in the server
#
# It never touches a server that is already there. Everything is in the resource group "social-war".

set -euo pipefail

GROUP="${GROUP:-social-war}"
VM=social-war
ADMIN=azureuser
REPO="${REPO:-https://github.com/pnarvaez-code/social-war.git}"
SIZES="${SIZES:-Standard_B2ats_v2 Standard_B1s}" # The free ones, without those of ARM
REGIONS="${REGIONS:-brazilsouth eastus2 eastus centralus southcentralus westus2 westus3 canadacentral northeurope}"
KEY="$HOME/.ssh/id_rsa"

say() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

command -v az >/dev/null || die "Run it in the Cloud Shell of https://portal.azure.com/"
az account show --output none 2>/dev/null || die "There is no Azure subscription. Open the free account first."

address() { az vm show -d -g "$GROUP" -n "$VM" --query fqdns -o tsv 2>/dev/null || true; }

# The Cloud Shell may forget the keys when it is closed, so the one that it has now is put in the server
connect() {
    domain="$(address)"
    [ -n "$domain" ] || die "There is no server yet. Create it with: bash azure.sh"
    [ -f "$KEY" ] || { mkdir -p -m 700 "$HOME/.ssh"; ssh-keygen -q -t rsa -b 3072 -N '' -f "$KEY"; }
    az vm user update -g "$GROUP" -n "$VM" -u "$ADMIN" --ssh-key-value "$(cat "$KEY.pub")" --output none
    ssh -t -i "$KEY" -o StrictHostKeyChecking=accept-new "$ADMIN@$domain" "$@"
}

case "${1:-create}" in
    create) ;;
    enter) connect; exit ;;
    update) connect "cd ~/social-war && git pull --ff-only && bash deploy/install.sh \$(cat ~/domain)"; exit ;;
    *) die "Unknown: $1. Use create, update or enter" ;;
esac

domain="$(address)"
[ -z "$domain" ] || die "The server is already there: https://$domain/  To update it: bash azure.sh update"
[ "$(az group exists -n "$GROUP")" = false ] || die "There is a resource group called $GROUP, but not the server. Look at it in the portal. If it has nothing you need, delete it there and run this again."

say "Subscription: $(az account show --query name -o tsv)"
for provider in Microsoft.Compute Microsoft.Network; do
    az provider register -n "$provider" --wait --output none
done

# The subscriptions of students only work in some regions
allowed="$(az policy assignment list --disable-scope-strict-match -o tsv \
    --query "[?displayName=='Allowed resource deployment regions'].parameters.listOfAllowedLocations.value[]" 2>/dev/null || true)"
if [ -n "$allowed" ]; then
    echo "This subscription only allows: $(echo $allowed)"
    first="$(for region in $REGIONS; do grep -x "$region" <<<"$allowed" || true; done)"
    REGIONS="$first $(grep -vxF "${first:-none}" <<<"$allowed" || true)"
fi

label="$VM-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
setup="$(mktemp)"
trap 'rm -f "$setup"' EXIT

# What the server does by itself the first time that it starts
write_setup() {
    cat >"$setup" <<EOF
#!/bin/bash
# Its output is in /var/log/cloud-init-output.log
set -eux
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q git curl caddy python3-venv
echo "$1" | sudo -u $ADMIN tee /home/$ADMIN/domain
sudo -u $ADMIN -H git clone -q --depth 1 $REPO /home/$ADMIN/social-war
cd /home/$ADMIN/social-war
sudo -u $ADMIN -H bash deploy/install.sh "$1"
EOF
}

created=
for region in $REGIONS; do
    for size in $SIZES; do
        found="$(az vm list-skus -l "$region" --size "$size" --resource-type virtualMachines -o tsv \
            --query "[?name=='$size' && length(restrictions)==\`0\`].name" 2>/dev/null || true)"
        [ -n "$found" ] || { echo "$region: no $size"; continue; }

        say "Creating $size in $region (some minutes)"
        domain="$label.$region.cloudapp.azure.com"
        write_setup "$domain"
        az group create -n "$GROUP" -l "$region" --output none || continue
        # 64 GB of Premium: the free disk. The one of 30 GB, which is the usual, is charged
        if az vm create -g "$GROUP" -n "$VM" -l "$region" --size "$size" --image Ubuntu2404 \
            --admin-username "$ADMIN" --generate-ssh-keys --nsg-rule SSH \
            --os-disk-size-gb 64 --storage-sku Premium_LRS \
            --public-ip-sku Standard --public-ip-address-dns-name "$label" \
            --custom-data "$setup" --output none
        then
            az vm open-port -g "$GROUP" -n "$VM" --port 80,443 --priority 900 --output none
            created=1
            break 2
        fi
        echo "Not possible there. Removing what was left, to try another one"
        az group delete -n "$GROUP" --yes --output none
    done
done
[ -n "$created" ] || die "No region has a free machine for this subscription now. Try later, or choose one: REGIONS=eastus bash azure.sh"

say "The server is installing the game. It takes from 5 to 10 minutes"
for _ in $(seq 90); do
    if curl -fsS --max-time 8 "https://$domain/health" 2>/dev/null; then
        say "Done. Playing at https://$domain/"
        exit 0
    fi
    printf .
    sleep 8
done
die "https://$domain/ does not answer yet. Open it again in some minutes. If it still fails:
    bash azure.sh enter
    sudo tail -n 40 /var/log/cloud-init-output.log"
